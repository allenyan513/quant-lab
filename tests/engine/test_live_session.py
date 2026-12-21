"""api.LiveSession (2026-12-20): a strategy kept running, one day at a time as the data arrives, as a `ql paper` or `ql live`
node holds it. It trades as one unbroken run of the same days does, because the days are the same code and nothing the
strategy keeps in memory is lost between them. A restart (a new session on the account the old one left): test_live_run.py."""
import csv
import json
from datetime import date

import pytest
from test_every_strategy import CASES, DEFAULT, RUNS
from test_timeline import truncate

from quantlab.data import calendar as cal
from quantlab.engine.api import STRATEGIES, LiveSession, open_live, run_algorithm
from quantlab.engine.loop import AlgorithmError
from quantlab.testing import cases as K

FIRST, LAST = date(2024, 12, 23), date(2024, 12, 31)       # the fake data ends 2024-12-31

# Other windows than test_every_strategy's, each with why.
LONGER = {
    "long_12m": (date(2024, 12, 2), date(2024, 12, 30), None),   # live it ranks on daily features: the fake data has them in Dec 2024
    "buffett_strategy": (date(2023, 2, 27), date(2023, 7, 31), {"cash_etf": "RSP"}),   # a quarter's random trading day, then the next
    "stock_bonds_7030": (date(2023, 6, 1), date(2023, 7, 14), {"bonds": "RSP"}),        # the July rebalance
}

COUNTS = """
class Counts(Algorithm):
    def initialize(self):
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.mornings = 0                              # kept in memory only: a restart every night would lose it
        self.rec = []
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)

    def morning(self):
        self.mornings += 1
        self.market_order(self.spy, self.mornings, tag=f"morning {self.mornings}")
        if self.mornings == int(self.get_parameter("quit_on", "0")):
            self.quit()
        if self.mornings == int(self.get_parameter("fail_on", "0")):
            raise RuntimeError("boom")

    def on_data(self, data):
        self.rec.append([str(self.time.date()), self.mornings, self.portfolio[self.spy].quantity])

    def on_end_of_algorithm(self):
        self.object_store.save("rec.json", json.dumps(self.rec))
"""


@pytest.fixture(scope="session")
def cut(store, tmp_path_factory):
    """cut(day): the fake data as it was at day's close, made once per day for the whole test run."""
    root, made = tmp_path_factory.mktemp("cut"), {}

    def at(day: date):
        if day not in made:
            made[day] = truncate(store, root / str(day), day)
        return made[day]
    return at


def _csv(path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _fills(state: dict) -> list[tuple]:
    return sorted((f["day"], f["sid"], round(float(f["quantity"]), 6), round(float(f["price"]), 6)) for f in state["fills"])


def _equity(state: dict) -> dict:
    return {d["day"]: round(d["equity"], 2) for d in state["days"]}


def _waiting(state: dict) -> list[tuple]:
    return [(o["sid"], o["quantity"], o["tag"]) for o in state["open_orders"]]


def _session(project, cut, tmp_path, tag="s", first=FIRST, **kw):
    return open_live(project, store=cut(cal.prev_session(first)), day=first, account=kw.pop("account", None),
                     objects_dir=tmp_path / f"{tag}-objects", run_dir=tmp_path / tag, run_id=tag, **kw)


def test_a_session_keeps_the_strategy_in_memory_and_trades_as_a_backtest(cut, tmp_path, runner):
    project = runner.project(COUNTS, name="counts")
    days = cal.sessions_between(FIRST, LAST)
    session = _session(project, cut, tmp_path)
    # begun: the first morning has run, as a backtest's first morning does, and its order waits for the open
    assert session.next_open == FIRST
    assert _waiting(session.state()) == [(K.SPY, 1.0, "morning 1")] and session.state()["days"] == []
    for i, day in enumerate(days, 1):
        state = session.advance(cut(day))                    # the data reaches `day`
        assert session.next_open == cal.next_session(day)
        assert [d["day"] for d in state["days"]] == [str(d) for d in days[:i]]
        assert _waiting(state) == [(K.SPY, float(i + 1), f"morning {i + 1}")]      # the next morning's order, counted on
    result = session.close()
    assert result.status == "completed" and session.result is result
    with pytest.raises(RuntimeError, match="the session is closed"):
        session.advance(cut(LAST))
    # on_data saw one strategy all along: its count and its holdings go on from day to day
    rec = json.loads((tmp_path / "s-objects" / "rec.json").read_text())
    assert rec == [[str(d), i, float(sum(range(1, i + 1)))] for i, d in enumerate(days, 1)]
    # the same fills, the same equity every day, as a backtest of those days
    r, _ = runner.run(project, FIRST, LAST)
    trades = [{**t, "sid": int(t["sid"])} for t in _csv(r.run_dir / "trades.csv")]
    assert _fills(state) == _fills({"fills": trades}) and len(trades) == len(days)
    assert _equity(state) == {row["day"]: round(float(row["equity"]), 2) for row in _csv(r.run_dir / "equity.csv")}


def test_a_session_catches_up_on_data_that_has_several_new_days(cut, tmp_path, runner):
    """A laptop that slept: the data has three more days when the node wakes. One advance a day, on the same data, is the
    same as an advance each evening."""
    project = runner.project(COUNTS, name="counts")
    days = cal.sessions_between(FIRST, LAST)
    daily = _session(project, cut, tmp_path, "daily")
    for day in days:
        a = daily.advance(cut(day))
    daily.close()
    late = _session(project, cut, tmp_path, "late")
    while late.next_open <= LAST:
        b = late.advance(cut(LAST))
    assert (_fills(a), _equity(a), _waiting(a)) == (_fills(b), _equity(b), _waiting(b))
    with pytest.raises(ValueError, match=f"needs data through {cal.next_session(LAST)}"):
        late.advance(cut(LAST))                              # the day it waits for now has no data yet
    assert late.result.status == "failed"


def test_a_new_session_resumes_from_the_account_the_last_one_left(cut, tmp_path, runner):
    """A restart, as QuantConnect redeploys: the strategy starts fresh (its count is gone), the account goes on: the order
    left fills, and the morning that placed it is replayed as warm-up and places nothing."""
    project = runner.project(COUNTS, name="counts")
    one = _session(project, cut, tmp_path, "one")
    s = one.advance(cut(FIRST))
    one.close()
    day = one.next_open
    account = {"cash": s["cash"], "positions": s["positions"], "orders": s["open_orders"], "next_order_id": s["next_order_id"]}
    two = LiveSession(project, store=cut(FIRST), day=day, account=account, resume=True, objects_dir=tmp_path / "two-objects",
                      run_dir=tmp_path / "two", run_id="two").begin()
    assert _waiting(two.state()) == [(K.SPY, 2.0, "morning 2")]                    # the account's, not placed again
    s2 = two.advance(cut(day))
    assert _fills(s2) == [(str(day), K.SPY, 2.0, _fills(s2)[0][3])]
    assert [p["quantity"] for p in s2["positions"]] == [3.0]
    assert _waiting(s2) == [(K.SPY, 2.0, "morning 2")]       # counted again from the restart: 1 in warm-up, 2 the next morning
    assert "placed or canceled an order while warming up" in (tmp_path / "two" / "log.txt").read_text()
    two.close()


def test_quit_and_a_strategy_error_end_the_session(cut, tmp_path, runner):
    project = runner.project(COUNTS, name="counts")
    quits = _session(project, cut, tmp_path, "quits", params={"quit_on": "2"})
    quits.advance(cut(FIRST))                                # the second morning calls quit()
    assert quits.stopped and quits.result.status == "completed"
    assert json.loads((tmp_path / "quits-objects" / "rec.json").read_text())       # on_end_of_algorithm ran

    fails = _session(project, cut, tmp_path, "fails", params={"fail_on": "2"})
    with pytest.raises(AlgorithmError, match="boom"):
        fails.advance(cut(FIRST))
    assert fails.result.status == "failed" and "boom" in fails.result.error
    assert json.loads((tmp_path / "fails" / "run.json").read_text())["status"] == "failed"

    with pytest.raises(ValueError, match="resume=True needs the account"):
        LiveSession(project, store=cut(FIRST), day=FIRST, account=None, resume=True, objects_dir=tmp_path / "o")


@pytest.mark.slow
@pytest.mark.parametrize("name", CASES)
def test_every_strategy_trades_day_by_day_as_its_backtest(name, store, cut, tmp_path, request):
    """Every strategy folder, unchanged: a session advanced one day at a time, on data that ends that day, gives the fills and
    the equity of every day that a backtest of the same days gives, and leaves the orders a run in one go leaves for the next
    open. Nothing in a strategy has to know that it runs live to keep what it remembers (a rebalance month, a counter, the
    four-step framework's state, a trained model)."""
    first, last, params = LONGER.get(name) or RUNS.get(name, DEFAULT)
    if (params or {}).get("version") == "t1":
        request.getfixturevalue("fake_models")                  # the fake model t1 (tests/engine/conftest.py)
    project = STRATEGIES / name
    bt = run_algorithm(project, store=store, start=first, end=last, params=params, run_dir=tmp_path / "bt",
                       objects_dir=tmp_path / "bt-objects", run_id="bt")
    assert bt.status == "completed", bt.error
    trades, equity = _csv(bt.run_dir / "trades.csv"), _csv(bt.run_dir / "equity.csv")
    assert trades, f"{name} does not trade in this window: the comparison would say nothing"
    once = run_algorithm(project, store=cut(last), start=first, end=cal.next_session(last), params=params, paper=True,
                         run_dir=tmp_path / "once", objects_dir=tmp_path / "once-objects", run_id="once")
    assert once.status == "completed", once.error

    session = _session(project, cut, tmp_path, first=first, params=params)
    for day in cal.sessions_between(first, last):
        state = session.advance(cut(day))
    assert session.close().status == "completed"
    assert _fills(state) == _fills({"fills": [{**t, "sid": int(t["sid"])} for t in trades]}), (
        f"{name}: the session traded differently from its backtest")
    assert _equity(state) == {row["day"]: round(float(row["equity"]), 2) for row in equity}, name
    assert _waiting(state) == _waiting(json.loads((once.run_dir / "paper.json").read_text())), name
