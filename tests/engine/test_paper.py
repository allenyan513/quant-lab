"""Paper trading (quantlab/live/paper.py): a Trader keeps the strategy in memory and trades one day for each day the data
gains. A new account starts the night before its first day, each trading day is written once, missed days are traded one
by one, a restart or a code change starts a new segment on the same account, and the account trades as its backtest does.

The fake data ends 2024-12-31; to play earlier evenings, `evening` gives the trader the data cut at that day's close, as it
is in production (the account's files stay in one place)."""
import csv
import json
from datetime import UTC, date, datetime

import pytest

from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.engine import registry
from quantlab.engine.api import run_algorithm
from quantlab.live import paper

CODE = """from quantlab.strategy import *

class Daily(Algorithm):
    def initialize(self):
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.mornings = 0                              # kept in memory only
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)
    def morning(self):
        self.mornings += 1
        self.market_order(self.spy, {qty}, tag=f"morning {{self.mornings}}")
        self.log(f"morning {{self.time.date()}}")
"""
NOW = datetime(2025, 1, 2, 12, 0, tzinfo=UTC)


@pytest.fixture
def strategies(tmp_path):
    root = tmp_path / "strategies"

    def write(qty=2):
        d = root / "daily"
        d.mkdir(parents=True, exist_ok=True)
        (d / "main.py").write_text(CODE.format(qty=qty))
        return root
    return write


@pytest.fixture
def desk(tmp_path, cut):
    """A trader on an empty data folder, and evening(day, root): its tick once the data reaches `day`."""
    settings = Settings(data_root=tmp_path / "data", code_version="test")
    traders = [paper.Trader(settings)]

    class Desk:
        root = settings.data_root

        def evening(self, day: date, root):
            folder = root / "daily"
            s = paper.PaperStrategy("daily", folder, registry.code_fingerprint(folder) or "")
            return traders[-1].tick(cut(day), s, day, now=NOW)

        def restart(self):
            """The node stops and is started again: a new trader, nothing in memory."""
            traders[-1].close()
            traders.append(paper.Trader(settings))

        def day(self, d: str, account="a1"):
            return paper.read_day(settings.data_root, "daily", account, date.fromisoformat(d))

        def accounts(self):
            return paper.read_accounts(settings.data_root, "daily")
    yield Desk()
    traders[-1].close()


def test_a_new_account_then_one_day_for_each_day_of_data(desk, strategies):
    root = strategies()
    state, detail = desk.evening(date(2024, 11, 29), root)           # the first evening: nothing has traded yet
    assert state == "done" and "live/daily/sim/a1/2024-11-29.json" in detail and "1 orders for 2024-12-02" in detail
    d0 = desk.day("2024-11-29")
    assert d0["equity"] == d0["cash"] == 100_000 and d0["positions"] == [] and d0["fills"] == []
    assert [(o["symbol"], o["quantity"]) for o in d0["orders_next"]] == [("SPY", 2)]   # placed 12-02 09:00, fills at its open
    assert [o["order_id"] for o in d0["open_orders"]] == [o["order_id"] for o in d0["orders_next"]]
    assert d0["benchmark"] is not None and d0["segment"] == 1 and d0["format"] == 2

    assert desk.evening(date(2024, 11, 29), root)[0] == "skipped"    # the same evening again: nothing changes
    desk.evening(date(2024, 12, 2), root)
    d1 = desk.day("2024-12-02")
    assert [f["quantity"] for f in d1["fills"]] == [2] and d1["positions"][0]["quantity"] == 2
    assert d1["positions"][0]["weight"] == pytest.approx(d1["positions"][0]["value"] / d1["equity"])
    assert [(o["placed"][:10], o["tag"]) for o in d1["orders_next"]] == [("2024-12-03", "morning 2")]   # the count goes on
    assert any("morning 2024-12-03" in line for line in d1["log"])
    index = paper.read_days(desk.root, "daily", "a1")
    assert [r["day"] for r in index["days"]] == ["2024-11-29", "2024-12-02"] and index["next_open"] == "2024-12-03"

    state, detail = desk.evening(date(2024, 12, 5), root)            # the laptop slept two evenings: three days at once
    assert "(3 days written)" in detail
    got = {d: desk.day(d) for d in ("2024-12-03", "2024-12-04", "2024-12-05")}
    assert [got[d]["positions"][0]["quantity"] for d in got] == [4, 6, 8]
    assert [got[d]["orders_next"][0]["tag"] for d in got] == ["morning 3", "morning 4", "morning 5"]   # each day traded, in turn
    assert {got[d]["positions"][0]["since"] for d in got} == {"2024-12-02"}           # held since the first fill
    assert [s["reason"] for s in desk.accounts()["accounts"][0]["segments"]] == ["new account"]


@pytest.mark.guard
def test_the_account_trades_as_its_backtest(desk, strategies, store, tmp_path):
    """The point of keeping the strategy in memory: what the account stores, day by day, is what a backtest of those days gives."""
    root = strategies(qty=3)
    first, last = date(2024, 12, 2), date(2024, 12, 12)
    for day in cal.sessions_between(cal.prev_session(first), last):
        desk.evening(day, root)
    bt = run_algorithm(root / "daily", store=store, start=first, end=last, run_dir=tmp_path / "bt", objects_dir=tmp_path / "o")
    with (bt.run_dir / "equity.csv").open() as f:
        equity = {r["day"]: round(float(r["equity"]), 2) for r in csv.DictReader(f)}
    with (bt.run_dir / "trades.csv").open() as f:
        trades = [(r["day"], float(r["quantity"]), round(float(r["price"]), 6)) for r in csv.DictReader(f)]
    index = paper.read_days(desk.root, "daily", "a1")
    assert {r["day"]: round(r["equity"], 2) for r in index["days"][1:]} == equity and len(equity) == 9
    stored = [(r["day"], f["quantity"], round(f["price"], 6)) for r in index["days"] for f in desk.day(r["day"])["fills"]]
    assert stored == trades and len(trades) == 9


def test_a_restart_goes_on_from_the_stored_account(desk, strategies):
    root = strategies()
    desk.evening(date(2024, 11, 29), root)
    desk.evening(date(2024, 12, 3), root)                             # holds 4, and an order waits for 12-04
    waiting = desk.day("2024-12-03")["open_orders"]
    desk.restart()
    state, detail = desk.evening(date(2024, 12, 3), root)             # started again the same evening: nothing new to trade
    assert state == "skipped" and "restarted: segment 2 starts fresh on the account as it was after 2024-12-03" in detail
    desk.evening(date(2024, 12, 5), root)
    d4, d5 = desk.day("2024-12-04"), desk.day("2024-12-05")
    assert [f["order_id"] for f in d4["fills"]] == [o["order_id"] for o in waiting]   # the order left filled, once
    assert d4["positions"][0]["quantity"] == 6 and d5["positions"][0]["quantity"] == 8 and d4["segment"] == 2
    assert d4["positions"][0]["since"] == "2024-12-02"
    # the strategy started fresh: its count began again (1 in the warm-up morning, which placed nothing)
    assert [o["tag"] for o in d4["orders_next"]] == ["morning 2"]
    assert len({o["order_id"] for d in ("2024-12-02", "2024-12-03", "2024-12-04", "2024-12-05") for o in desk.day(d)["fills"]}) == 4
    [a1] = desk.accounts()["accounts"]
    assert [(s["n"], s["start"], s["end"], s["from"], s["reason"]) for s in a1["segments"]] == [
        (1, "2024-12-02", "2024-12-03", None, "new account"), (2, "2024-12-04", None, "2024-12-03", "restarted")]
    assert (desk.root / "live" / "daily" / "sim" / "a1" / "runs" / "s1" / "run.json").is_file()


def test_a_code_change_restarts_the_strategy_in_the_same_trader(desk, strategies):
    desk.evening(date(2024, 11, 29), strategies(qty=2))
    desk.evening(date(2024, 12, 3), strategies(qty=2))                # holds 4 after 12-03
    _state, detail = desk.evening(date(2024, 12, 5), strategies(qty=10))   # the code changed; the node was not restarted
    assert "code changed: segment 2 starts fresh" in detail
    [a1] = desk.accounts()["accounts"]
    assert [(s["n"], s["start"], s["end"], s["from"], s["reason"]) for s in a1["segments"]] == [
        (1, "2024-12-02", "2024-12-03", None, "new account"), (2, "2024-12-04", None, "2024-12-03", "code changed")]
    d4, d5 = desk.day("2024-12-04"), desk.day("2024-12-05")
    # the order the old code left (2) fills on 12-04; the new code's orders (10) from 12-05 on
    assert d4["segment"] == 2 and d4["positions"][0]["quantity"] == 4 + 2 and d5["positions"][0]["quantity"] == 16
    before = desk.day("2024-12-03")
    assert before["segment"] == 1 and before["positions"][0]["quantity"] == 4          # stored days never change


def test_a_segment_with_an_old_fingerprint_is_not_a_code_change(desk, strategies):
    """Segments recorded before fingerprints changed format (2026-12-03) can't be compared: a restart on one is a restart,
    not a change of code nobody made (Allen 2026-12-03)."""
    root = strategies(qty=2)
    desk.evening(date(2024, 11, 29), root)
    desk.evening(date(2024, 12, 2), root)
    desk.restart()
    path = desk.root / paper.accounts_path("daily")
    accounts = json.loads(path.read_text())
    accounts["accounts"][0]["segments"][0]["code"] = "3dec662f8de8"           # the format before 2026-12-03
    path.write_text(json.dumps(accounts))
    _state, detail = desk.evening(date(2024, 12, 3), root)
    assert "restarted: segment 2" in detail
    assert desk.accounts()["accounts"][0]["segments"][1]["code"].startswith("2-")


def test_a_format_1_account_goes_on(desk, strategies):
    """An account stored by the replays before 2026-12-20: no open_orders or next_order_id in its days."""
    root = strategies()
    desk.evening(date(2024, 11, 29), root)
    desk.evening(date(2024, 12, 2), root)
    desk.restart()
    f = desk.root / paper.day_path("daily", "a1", date(2024, 12, 2))
    doc = json.loads(f.read_text())
    doc.update(format=1, drift=None, backfilled=False)
    del doc["open_orders"], doc["next_order_id"]
    f.write_text(json.dumps(doc))
    desk.evening(date(2024, 12, 3), root)
    d3 = desk.day("2024-12-03")
    assert d3["format"] == 2 and d3["positions"][0]["quantity"] == 4 and [f["quantity"] for f in d3["fills"]] == [2]


def test_a_failing_strategy_raises_and_stores_nothing(desk, strategies):
    root = strategies()
    (root / "daily" / "main.py").write_text(CODE.format(qty="1 / 0"))
    with pytest.raises(paper.PaperError, match=r"could not start for 2024-12-02.*ZeroDivisionError"):
        desk.evening(date(2024, 11, 29), root)
    assert desk.accounts() is None


def test_a_strategy_that_fails_later_keeps_the_days_before(desk, strategies):
    root = strategies()
    desk.evening(date(2024, 11, 29), root)
    desk.evening(date(2024, 12, 2), root)
    (root / "daily" / "main.py").write_text(CODE.format(qty="1 / 0"))          # the edit that breaks it
    with pytest.raises(paper.PaperError, match="ZeroDivisionError"):
        desk.evening(date(2024, 12, 3), root)
    index = paper.read_days(desk.root, "daily", "a1")
    assert index["latest"] == "2024-12-02"                                     # 12-03 is not stored: the strategy never got there
    (root / "daily" / "main.py").write_text(CODE.format(qty=2))               # fixed: the account goes on from 12-02
    desk.evening(date(2024, 12, 3), root)
    assert desk.day("2024-12-03")["positions"][0]["quantity"] == 4
