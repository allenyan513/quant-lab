"""api.live_run (2026-12-20): one QC-style live run for ql paper and ql live. The strategy starts fresh from an account, warms up,
goes live at T's open (the orders left fill), and stops at D's open with D's orders waiting."""
import csv
import json
from datetime import date

import pytest
from test_timeline import truncate

from quantlab.data import calendar as cal
from quantlab.engine.api import live_run, run_algorithm
from quantlab.testing import cases as K

T, D = date(2024, 12, 31), date(2025, 1, 2)          # the fake data ends 2024-12-31; D is the next trading day

LIVE = """
class Live(Algorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.set_warm_up(3)
        self.runs = int(self.object_store.read("runs")) + 1 if self.object_store.contains_key("runs") else 1
        self.object_store.save("runs", str(self.runs))
        self.rec = []
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)

    def morning(self):
        self.rec.append(["09:00", str(self.time.date()), self.is_warming_up])
        self.market_order(self.spy, 3, tag="morning")

    def on_warmup_finished(self):
        self.rec.append(["finished", str(self.time), self.portfolio[self.spy].quantity])

    def on_order_event(self, e):
        self.rec.append(["event", str(self.time), e.order_id, e.status.name])

    def on_end_of_algorithm(self):
        self.object_store.save("rec.json", json.dumps({"rec": self.rec, "runs": self.runs}))
"""

ACCOUNT = {"cash": 10_000.0, "positions": [{"sid": K.SPY, "quantity": 5, "avg_price": 400.0}],
           "orders": [{"order_id": 7, "sid": K.SPY, "quantity": 2, "tag": "left", "placed": "2024-12-30T09:00"}],
           "next_order_id": 8}


def _live(tmp_path, project, store, tag, **kw):
    r = live_run(project, store=store, last=kw.pop("last", T), account=kw.pop("account", ACCOUNT),
                 objects_dir=tmp_path / "objects", run_dir=tmp_path / "runs" / tag, run_id=tag, **kw)
    assert r.status == "completed", r.error
    return r, json.loads((r.run_dir / "paper.json").read_text()), json.loads((tmp_path / "objects" / "rec.json").read_text())


def test_a_paper_night(store, tmp_path, runner):
    project = runner.project(LIVE, name="live")
    r, state, got = _live(tmp_path, project, store, "n1")
    warm = [str(d) for d in cal.sessions_between(date(2024, 12, 20), cal.prev_session(T))[-3:]]
    # warm-up: the 3 days before T, then T's 09:00 (it ran last night and placed order 7): all refused
    assert [x[1] for x in got["rec"] if x[0] == "09:00" and x[2]] == [*warm, str(T)]
    # live at T's open, holding what the account held; then order 7 fills at T's open and the strategy hears of it
    i = got["rec"].index(["finished", f"{T} 09:30:00", 5.0])
    assert got["rec"][i + 1] == ["event", f"{T} 09:30:00", 7, "FILLED"]
    # T's close marks the account; D's 09:00 order waits for D's open, with the next id
    assert [d["day"] for d in state["days"]] == [str(T)]
    assert state["days"][0]["positions"][0]["quantity"] == 7
    assert [(o["order_id"], o["placed"]) for o in state["open_orders"]] == [(8, f"{D}T09:00")]
    assert state["next_order_id"] == 9
    assert json.loads((r.run_dir / "run.json").read_text())["kind"] == "paper"
    assert "live from 2024-12-31's open, starting from the account left: 1 positions, 1 open orders" in (r.run_dir / "log.txt").read_text()


def test_the_object_store_lives_on_between_runs(store, tmp_path, runner):
    project = runner.project(LIVE, name="live")
    _live(tmp_path, project, store, "n1")
    _, _, got = _live(tmp_path, project, store, "n2")
    assert got["runs"] == 2


def test_a_real_brokers_account_skips_ts_open(store, tmp_path, runner):
    """opened=True: the account is already after T's open, so nothing fills there; the strategy still trades from T's open."""
    project = runner.project(LIVE, name="live")
    account = {**ACCOUNT, "orders": []}
    r, state, got = _live(tmp_path, project, store, "ib", account=account, opened=True, kind="live")
    assert state["fills"] == []
    assert state["days"][0]["positions"][0]["quantity"] == 5
    assert [o["placed"][:10] for o in state["open_orders"]] == [str(D)]
    assert ["finished", f"{T} 09:30:00", 5.0] in got["rec"]
    assert json.loads((r.run_dir / "run.json").read_text())["kind"] == "live"


def test_a_live_run_needs_data_through_t(store, tmp_path, runner):
    project = runner.project(LIVE, name="live")
    r = live_run(project, store=store, last=D, account=ACCOUNT, objects_dir=tmp_path / "o", run_dir=tmp_path / "r", run_id="x")
    assert r.status == "failed" and "needs data through 2025-01-02" in r.error


DAILY = """
class Daily(Algorithm):
    def initialize(self):
        self.set_start_date(2024, 12, 23)
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), lambda: self.market_order(self.spy, 2))
"""


def test_nights_in_a_row_reconcile_with_a_backtest(store, tmp_path, runner):
    """A strategy with no state: live runs night after night move the account as the backtest does, to the cent. The opening
    night opens the account at its close (opened=True); its cash then earns the weekend before the first day, which the
    backtest's first close doesn't count, so the days are compared by their change."""
    project = runner.project(DAILY, name="daily")
    first, last = date(2024, 12, 23), date(2024, 12, 27)
    bt = run_algorithm(project, store=store, start=first, end=last, run_dir=tmp_path / "bt", objects_dir=tmp_path / "bto", run_id="bt")
    equity_bt = {r["day"]: float(r["equity"]) for r in csv.DictReader((bt.run_dir / "equity.csv").read_text().splitlines())}
    account, equity = {"cash": 100_000.0, "positions": [], "orders": []}, {}
    nights = cal.sessions_between(cal.prev_session(first), cal.prev_session(last))
    for t in nights:
        night = truncate(store, tmp_path / f"data-{t}", t)
        r = live_run(project, store=night, last=t, account=account, objects_dir=tmp_path / "objects",
                     run_dir=tmp_path / f"run-{t}", run_id=str(t), opened=t == nights[0])
        assert r.status == "completed", r.error
        s = json.loads((r.run_dir / "paper.json").read_text())
        equity.update({d["day"]: d["equity"] for d in s["days"]})
        account = {"cash": s["cash"], "positions": s["positions"], "orders": s["open_orders"], "next_order_id": s["next_order_id"]}
    assert equity[str(nights[0])] == 100_000.0
    days = cal.sessions_between(first, cal.prev_session(last))
    for a, b in zip(days, days[1:], strict=False):
        assert equity[str(b)] - equity[str(a)] == pytest.approx(equity_bt[str(b)] - equity_bt[str(a)], abs=0.01), b


def test_days_the_strategy_missed(store, tmp_path, runner):
    """The account is at an older close (a laptop that slept): from the day after, the broker trades (the orders left fill,
    each close marks the account); the strategy warms up through those days, placing nothing, and goes live at T's open."""
    project = runner.project(LIVE, name="live")
    account = {**ACCOUNT, "as_of": "2024-12-26",
               "orders": [{"order_id": 7, "sid": K.SPY, "quantity": 2, "tag": "left", "placed": "2024-12-26T16:30"}]}
    _, state, got = _live(tmp_path, project, store, "gap", account=account)
    assert [d["day"] for d in state["days"]] == ["2024-12-27", "2024-12-30", "2024-12-31"]
    assert [d["positions"][0]["quantity"] for d in state["days"]] == [7, 7, 7]
    assert [f["day"] for f in state["fills"]] == ["2024-12-27"]
    assert [x[1] for x in got["rec"] if x[0] == "09:00" and x[2]][-3:] == ["2024-12-27", "2024-12-30", "2024-12-31"]
    assert ["finished", f"{T} 09:30:00", 7.0] in got["rec"]
    assert [o["placed"][:10] for o in state["open_orders"]] == [str(D)]


def test_an_account_already_at_t_is_refused(store, tmp_path, runner):
    project = runner.project(LIVE, name="live")
    with pytest.raises(ValueError, match="needs one from before it"):
        live_run(project, store=store, last=T, account={**ACCOUNT, "as_of": str(T)}, objects_dir=tmp_path / "o")
