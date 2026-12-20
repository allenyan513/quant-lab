"""Paper trading nights (quantlab/live/paper.py): a new account starts the night before its first day, each night is a live run
from the last stored day (engine/api.live_run), each trading day is written once, missed days are written the next night with
the orders left filled and nothing new placed, a code change starts a new segment that keeps the account.

The fake data ends 2024-12-31; to play earlier nights, `night` cuts what the engine sees as the last day of data to the day
before D, as it is in production."""
import json
from datetime import UTC, date, datetime

import pytest

from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.engine import context, registry
from quantlab.live import paper

CODE = """from quantlab.strategy import *

class Daily(Algorithm):
    def initialize(self):
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)
    def morning(self):
        self.market_order(self.spy, {qty}, tag="morning")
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
def night(monkeypatch, fresh_store):
    """night(D): run the paper step for D with the data ending the day before."""
    settings = Settings(data_root=fresh_store.root, code_version="test")

    def run(d: date, root):
        last = cal.prev_session(d)
        monkeypatch.setattr(context.Context, "data_last_day", property(lambda self: last))
        folder = root / "daily"
        s = paper.PaperStrategy("daily", folder, registry.code_fingerprint(folder) or "")
        return paper.step(settings, fresh_store, s, d, now=NOW)
    return run


def _day(store, account, d):
    return paper.read_day(store.root, "daily", account, d)


def test_a_new_account_then_one_day_per_night(night, strategies, fresh_store):
    root = strategies()
    state, detail = night(date(2024, 12, 2), root)                   # first night: nothing has traded yet
    assert state == "done" and "paper/daily/a1/2024-11-29.json" in detail
    d0 = _day(fresh_store, "a1", date(2024, 11, 29))
    assert d0["equity"] == d0["cash"] == 100_000 and d0["positions"] == [] and d0["fills"] == []
    assert [(o["symbol"], o["quantity"]) for o in d0["orders_next"]] == [("SPY", 2)]   # placed 12-02 09:00, fills at its open
    assert d0["benchmark"] is not None and d0["segment"] == 1 and not d0["backfilled"]

    assert night(date(2024, 12, 2), root)[0] == "skipped"            # the same night again: nothing changes
    state, detail = night(date(2024, 12, 3), root)
    d1 = _day(fresh_store, "a1", date(2024, 12, 2))
    assert [f["quantity"] for f in d1["fills"]] == [2] and d1["positions"][0]["quantity"] == 2
    assert d1["positions"][0]["weight"] == pytest.approx(d1["positions"][0]["value"] / d1["equity"])
    assert [o["placed"][:10] for o in d1["orders_next"]] == ["2024-12-03"]
    assert any("morning 2024-12-03" in line for line in d1["log"])
    index = paper.read_days(fresh_store.root, "daily", "a1")
    assert [r["day"] for r in index["days"]] == ["2024-11-29", "2024-12-02"] and index["next_open"] == "2024-12-03"

    _state, detail = night(date(2024, 12, 6), root)                  # two nights missed: all three days written
    got = {d: _day(fresh_store, "a1", date.fromisoformat(d)) for d in ("2024-12-03", "2024-12-04", "2024-12-05")}
    assert [got[d]["backfilled"] for d in got] == [True, True, False]
    # the order left for 12-03 filled; the strategy was down on 12-03 and 12-04 (it warmed up through them): no new orders
    assert [got[d]["positions"][0]["quantity"] for d in got] == [4, 4, 4]
    assert [len(got[d]["orders_next"]) for d in got] == [0, 0, 1]
    assert {got[d]["positions"][0]["since"] for d in got} == {"2024-12-02"}           # held since the first fill, across nights
    assert "2 trading days missed (2024-12-03 to 2024-12-04)" in detail
    assert got["2024-12-05"]["format"] == 2 and got["2024-12-05"]["next_order_id"] == 4


def test_a_code_change_starts_a_segment_that_keeps_the_account(night, strategies, fresh_store):
    for d in (2, 3, 4):
        night(date(2024, 12, d), strategies(qty=2))                   # holds 4 after 12-03, 2 more ordered for 12-04
    _state, detail = night(date(2024, 12, 5), strategies(qty=10))      # the code changed on main
    assert "segment 1 ended, segment 2 starts" in detail
    night(date(2024, 12, 6), strategies(qty=10))
    accounts = paper.read_accounts(fresh_store.root, "daily")
    [a1] = accounts["accounts"]
    assert [(s["n"], s["start"], s["end"], s["from"]) for s in a1["segments"]] == [
        (1, "2024-12-02", "2024-12-03", None), (2, "2024-12-04", None, "2024-12-03")]
    d4, d5 = _day(fresh_store, "a1", date(2024, 12, 4)), _day(fresh_store, "a1", date(2024, 12, 5))
    assert d4["segment"] == 2 and d4["positions"][0]["quantity"] == 6 and d5["positions"][0]["quantity"] == 16
    before = _day(fresh_store, "a1", date(2024, 12, 3))
    assert before["segment"] == 1 and before["positions"][0]["quantity"] == 4          # stored days never change


def test_a_segment_with_an_old_fingerprint_goes_on(night, strategies, fresh_store):
    """Segments recorded before fingerprints changed format (2026-12-03) can't be compared: the segment goes on, with the new one
    recorded, rather than every account starting a segment for a change nobody made (Allen 2026-12-03)."""
    root = strategies(qty=2)
    night(date(2024, 12, 2), root)
    path = fresh_store.root / paper.accounts_path("daily")
    accounts = json.loads(path.read_text())
    accounts["accounts"][0]["segments"][0]["code"] = "3dec662f8de8"           # the format before 2026-12-03
    path.write_text(json.dumps(accounts))
    _state, detail = night(date(2024, 12, 4), root)
    assert "new format" in detail and "segment 2" not in detail
    [a1] = paper.read_accounts(fresh_store.root, "daily")["accounts"]
    assert [s["n"] for s in a1["segments"]] == [1] and a1["segments"][0]["code"].startswith("2-")
    _state, detail = night(date(2024, 12, 6), strategies(qty=10))            # a real change after that still starts one
    assert "segment 1 ended, segment 2 starts" in detail


STATEFUL = """from quantlab.strategy import *

class Counter(Algorithm):
    def initialize(self):
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.nights = int(self.object_store.read("nights")) if self.object_store.contains_key("nights") else 0
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)
    def on_warmup_finished(self):
        self.nights += 1
        self.object_store.save("nights", str(self.nights))
    def morning(self):
        if not self.is_warming_up:
            self.market_order(self.spy, self.nights, tag=f"night {self.nights}")
"""


def test_the_object_store_carries_state_from_night_to_night(night, strategies, fresh_store):
    root = strategies()
    (root / "daily" / "main.py").write_text(STATEFUL)
    for d in (2, 3, 4):
        night(date(2024, 12, d), root)
    assert [o["quantity"] for o in _day(fresh_store, "a1", date(2024, 12, 3))["orders_next"]] == [3]
    assert (fresh_store.root / "paper" / "daily" / "a1" / "objects" / "nights").read_text() == "3"


def test_a_format_1_day_carries_on(night, strategies, fresh_store):
    """An account written by replays (format 1, before 2026-12-20) goes on from its last day."""
    root = strategies()
    night(date(2024, 12, 2), root)
    f = fresh_store.root / paper.day_path("daily", "a1", date(2024, 11, 29))
    doc = json.loads(f.read_text())
    doc.pop("next_order_id")
    f.write_text(json.dumps({**doc, "format": 1, "drift": None}))
    night(date(2024, 12, 3), root)
    d1 = _day(fresh_store, "a1", date(2024, 12, 2))
    assert d1["positions"][0]["quantity"] == 2 and [o["order_id"] for o in d1["orders_next"]] == [2]


def test_a_failing_strategy_raises_and_stores_nothing(night, strategies, fresh_store, tmp_path):
    root = strategies()
    (root / "daily" / "main.py").write_text(CODE.format(qty="1 / 0"))
    with pytest.raises(paper.PaperError, match="failed"):
        night(date(2024, 12, 2), root)
    assert paper.read_accounts(fresh_store.root, "daily") is None
