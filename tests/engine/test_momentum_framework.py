"""momentum_framework explains its signals: each insight's tag gives the rule, the rank and the momentum_12_1 score, and the
tag reaches the daily insights file (insights/<date>.json). The pick itself is unchanged: tests/engine/golden/momentum_framework.json
(trades, equity, insights) still matches without being rewritten."""
import importlib.util
import json
from datetime import date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from quantlab.engine.api import STRATEGIES


def _alpha_class():
    spec = importlib.util.spec_from_file_location("momentum_framework_main", STRATEGIES / "momentum_framework" / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.MomentumFrameworkAlpha


class FakeAlgorithm:
    """Just what the alpha reads: the clock and a features table (index = symbol)."""

    def __init__(self, when: datetime, scores: dict):
        self.time = when
        self.scores = scores

    def features(self, names=None, grid=None):
        return pd.DataFrame({"momentum_12_1": pd.Series(self.scores, dtype=float)})


def test_tag_gives_rule_rank_and_score_and_the_pick_is_unchanged():
    """Top 2 of five scores (one missing): the two largest are UP, with rank and score in the tag. Next month a stock
    that dropped out gets FLAT with its new rank, and one with no score says so."""
    alpha = _alpha_class()(top=2)
    march = {"AAA": 0.30, "BBB": 0.10, "CCC": 0.50, "DDD": -0.20, "EEE": None}
    got = alpha.update(FakeAlgorithm(datetime(2024, 3, 1), march), SimpleNamespace())
    expected = set(pd.Series(march, dtype=float).dropna().nlargest(2).index)               # the rule as it was before the tags
    assert {i.symbol for i in got if i.direction.name == "UP"} == expected == {"CCC", "AAA"}
    tags = {i.symbol: i.tag for i in got}
    assert tags["CCC"] == "momentum_12_1 rank 1/4, score 0.5000: in top 2"
    assert tags["AAA"] == "momentum_12_1 rank 2/4, score 0.3000: in top 2"

    april = {"AAA": 0.05, "BBB": 0.40, "CCC": None, "DDD": 0.20}
    got = alpha.update(FakeAlgorithm(datetime(2024, 4, 1), april), SimpleNamespace())
    tags = {(i.symbol, i.direction.name): i.tag for i in got}
    assert tags == {("BBB", "UP"): "momentum_12_1 rank 1/3, score 0.4000: in top 2",
                    ("DDD", "UP"): "momentum_12_1 rank 2/3, score 0.2000: in top 2",
                    ("AAA", "FLAT"): "momentum_12_1 rank 3/3, score 0.0500: out of top 2",
                    ("CCC", "FLAT"): "momentum_12_1: no score this month, out of top 2"}


@pytest.mark.slow
def test_the_reason_is_in_the_insights_file(runner):
    """End to end on the fake data: every insight written by Results to insights/<date>.json carries its reason."""
    r, out = runner.run(STRATEGIES / "momentum_framework", date(2023, 1, 1), date(2023, 4, 28), tag="reasons")
    assert r.status == "completed", r.error
    rows = [i for p in sorted((out.run_dir / "insights").glob("*.json"))
            for i in json.loads(p.read_text(encoding="utf-8"))["insights"]]
    ups = [i for i in rows if i["direction"] == "up"]
    assert ups, "no UP insight on the fake data: pick another window"
    assert all(i["tag"].startswith("momentum_12_1 rank ") and i["tag"].endswith(": in top 20") for i in ups)
    assert all(i["tag"].endswith(": out of top 20") for i in rows if i["direction"] == "flat")
