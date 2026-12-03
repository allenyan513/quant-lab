"""The engine side of paper trading (quantlab/engine/paper.py): a replay equals a backtest of the same days, the last day runs only
up to its open, a new segment starts from the previous one's account, and training is allowed."""
import csv
import json
from datetime import date

import pytest

from quantlab.engine.api import run_algorithm
from quantlab.testing import cases as K

DAILY = """
class Daily(QCAlgorithm):
    def initialize(self):
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(12, 0), self.noon)
    def morning(self):
        self.market_order(self.spy, 2, tag="morning")
    def noon(self):
        self.log(f"noon {self.time.date()}")
"""

START, LAST, D = date(2024, 12, 2), date(2024, 12, 31), date(2025, 1, 2)     # the fake data ends 2024-12-31; D is the next trading day


def _run(tmp_path, project, start, end, tag, **kw):
    r = run_algorithm(project, store=kw.pop("store"), start=start, end=end, run_dir=tmp_path / "runs" / tag,
                      objects_dir=tmp_path / "objects" / tag, run_id=tag, **kw)
    assert r.status == "completed", r.error
    return r


def test_replay_equals_backtest_and_stops_at_the_open(store, tmp_path, runner):
    project = runner.project(DAILY, name="daily")
    bt = _run(tmp_path, project, START, LAST, "bt", store=store)
    pp = _run(tmp_path, project, START, D, "pp", store=store, paper=True)
    state = json.loads((pp.run_dir / "paper.json").read_text())
    equity_bt = [r["equity"] for r in csv.DictReader((bt.run_dir / "equity.csv").read_text().splitlines())]
    assert [d["equity"] for d in state["days"]] == pytest.approx([float(x) for x in equity_bt])
    assert state["days"][-1]["day"] == "2024-12-31" and state["days"][-1]["positions"][0]["symbol"] == "SPY"
    assert [o["placed"][:10] for o in state["open_orders"]] == ["2025-01-02"]          # D's 09:00 order waits for D's open
    log = (pp.run_dir / "log.txt").read_text()
    assert "noon 2024-12-31" in log and "noon 2025-01-02" not in log                  # nothing after D's open runs
    assert json.loads((pp.run_dir / "run.json").read_text())["kind"] == "paper"


def test_seeded_segment_keeps_the_account(store, tmp_path, runner):
    project = runner.project(DAILY, name="daily")
    initial = {"cash": 5_000.0, "positions": [{"sid": K.SPY, "quantity": 100, "avg_price": 400.0}]}
    pp = _run(tmp_path, project, date(2024, 12, 30), D, "seg2", store=store, paper=True, initial=initial)
    state = json.loads((pp.run_dir / "paper.json").read_text())
    first = state["days"][0]
    assert first["positions"][0]["quantity"] == 102 and first["positions"][0]["avg_price"] != 400.0   # 100 carried + 2 bought at the open
    assert first["cash"] < 5_000.0 and state["seeded"]
    assert "starts from the previous segment's account" in (pp.run_dir / "log.txt").read_text()


def test_training_is_allowed_in_paper_but_not_live(store, tmp_path, runner):
    code = """
class T(QCAlgorithm):
    def initialize(self):
        self.schedule.training(self.date_rules.every_day(), self.time_rules.at(8, 0), self.fit)
    def fit(self):
        self.log("trained")
"""
    project = runner.project(code, name="trains")
    pp = _run(tmp_path, project, LAST, D, "train-paper", store=store, paper=True)
    assert "trained" in (pp.run_dir / "log.txt").read_text()
    live = run_algorithm(project, store=store, start=D, end=D, live_mode=True, run_dir=tmp_path / "runs" / "live",
                         objects_dir=tmp_path / "objects" / "live", run_id="live")
    assert live.status == "failed" and "only in backtests" in live.error
