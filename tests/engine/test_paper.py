"""Paper trading nights (quantlab/live/paper.py): a new account starts the night before its first day, each trading day is written
once, missed nights are filled from the same replay, a code change starts a new segment that keeps the account, and turning
paper off ends the account (on again = a new one).

The fake data ends 2024-12-31; to play earlier nights, `night` cuts what the engine sees as the last day of data to the day
before D, as it is in production."""
import json
from datetime import UTC, date, datetime

import pytest

from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.engine import context
from quantlab.live import paper

CODE = """from AlgorithmImports import *

class Daily(QCAlgorithm):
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

    def write(qty=2, enabled=True):
        d = root / "daily"
        d.mkdir(parents=True, exist_ok=True)
        (d / "main.py").write_text(CODE.format(qty=qty))
        (d / "config.json").write_text(json.dumps({"paper_trade": {"enabled": enabled}}))
        return root
    return write


@pytest.fixture
def night(monkeypatch, fresh_store):
    """night(D): run the paper step for D with the data ending the day before."""
    settings = Settings(data_root=fresh_store.root, code_version="test")

    def run(d: date, root):
        last = cal.prev_session(d)
        monkeypatch.setattr(context.Context, "data_last_day", property(lambda self: last))
        [s] = paper.paper_strategies(root)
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

    night(date(2024, 12, 6), root)                                   # two nights missed: both days written, marked backfilled
    got = {d: _day(fresh_store, "a1", date.fromisoformat(d)) for d in ("2024-12-03", "2024-12-04", "2024-12-05")}
    assert [got[d]["backfilled"] for d in got] == [True, True, False]
    assert [got[d]["positions"][0]["quantity"] for d in got] == [4, 6, 8]
    assert {got[d]["positions"][0]["since"] for d in got} == {"2024-12-02"}           # held since the first fill, across nights
    assert got["2024-12-05"]["drift"] is None


def test_a_code_change_starts_a_segment_that_keeps_the_account(night, strategies, fresh_store):
    night(date(2024, 12, 2), strategies(qty=2))
    night(date(2024, 12, 4), strategies(qty=2))                       # holds 4 after 12-03
    _state, detail = night(date(2024, 12, 6), strategies(qty=10))      # the code changed on main
    assert "segment 1 ended, segment 2 starts" in detail
    accounts = paper.read_accounts(fresh_store.root, "daily")
    [a1] = accounts["accounts"]
    assert [(s["n"], s["start"], s["end"], s["from"]) for s in a1["segments"]] == [
        (1, "2024-12-02", "2024-12-03", None), (2, "2024-12-04", None, "2024-12-03")]
    d4, d5 = _day(fresh_store, "a1", date(2024, 12, 4)), _day(fresh_store, "a1", date(2024, 12, 5))
    assert d4["segment"] == 2 and d4["positions"][0]["quantity"] == 4 + 10 and d5["positions"][0]["quantity"] == 24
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


def test_switched_off_ends_the_account_and_on_again_opens_a_new_one(night, strategies, fresh_store):
    settings = Settings(data_root=fresh_store.root, code_version="test")
    night(date(2024, 12, 2), strategies())
    night(date(2024, 12, 4), strategies())
    root = strategies(enabled=False)
    assert paper.off_strategies(root) == ["daily"] and paper.paper_strategies(root) == []
    assert paper.close_off(settings, fresh_store.root, ["daily"], now=NOW) == ["daily"]
    assert paper.close_off(settings, fresh_store.root, ["daily"], now=NOW) == []        # nothing running any more
    night(date(2024, 12, 9), strategies(enabled=True))
    accounts = paper.read_accounts(fresh_store.root, "daily")["accounts"]
    assert [(a["id"], a["status"], a["start"], a["end"]) for a in accounts] == [
        ("a1", "ended", "2024-12-02", "2024-12-03"), ("a2", "running", "2024-12-09", None)]
    assert _day(fresh_store, "a2", date(2024, 12, 6))["equity"] == 100_000              # fresh cash


def test_drift_is_marked_on_the_new_day(night, strategies, fresh_store):
    root = strategies()
    night(date(2024, 12, 2), root)
    night(date(2024, 12, 4), root)
    f = fresh_store.root / paper.days_path("daily", "a1")
    index = json.loads(f.read_text())
    index["days"][-1]["equity"] += 50                                 # as if the data under 12-03 was corrected since
    f.write_text(json.dumps(index))
    night(date(2024, 12, 5), root)
    drift = _day(fresh_store, "a1", date(2024, 12, 4))["drift"]
    assert drift["first_day"] == "2024-12-03" and drift["stored_equity"] - drift["replay_equity"] == pytest.approx(50)


def test_a_failing_strategy_raises_and_stores_nothing(night, strategies, fresh_store, tmp_path):
    root = strategies()
    (root / "daily" / "main.py").write_text(CODE.format(qty="1 / 0"))
    with pytest.raises(paper.PaperError, match="failed"):
        night(date(2024, 12, 2), root)
    assert paper.read_accounts(fresh_store.root, "daily") is None


def test_the_repo_paper_strategies_are_the_configs_that_turn_it_on():
    """The nightly paper step runs exactly the strategies whose config.json has paper_trade.enabled (long_12m since 2026-12-02)."""
    from quantlab.engine import strategy_config
    good, _ = strategy_config.load_all(paper.STRATEGIES)
    assert [s.id for s in paper.paper_strategies()] == sorted(c.name for c in good if c.paper_trade.enabled)
