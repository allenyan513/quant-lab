"""Evaluator: backtest directories made by make_runs (insights/<date>.json) -> evaluation.json."""
import json

import pandas as pd
import pytest

from quantlab.research.evaluate import evaluate_run, read_scores
from quantlab.research.grading import evaluate, to_evaluation
from quantlab.research.panel import load_panel
from quantlab.testing.fixtures import make_runs


@pytest.fixture
def runs(fresh_store):
    return fresh_store, make_runs(fresh_store, n=3)


def test_evaluate_run_writes_k12(runs):
    store, ids = runs
    run_dir = store.root / "runs" / ids[0]
    (run_dir / "evaluation.json").unlink()                       # the fake data ships with a made-up one; delete it and recompute
    summary = evaluate_run(run_dir, store)
    out = json.loads((run_dir / "evaluation.json").read_text())
    assert out["summary"] == summary
    assert out["horizon"] == 12 and out["grid"] == "M"
    assert set(summary) >= {"main", "main_t", "main_2008_2020", "main_2021", "s_d", "s_d_t", "ex_s_t", "changed",
                            "coverage", "passed", "checks"}
    assert out["monthly"][0]["date"] == "2020-01-02" and out["monthly"][-1]["date"] == "2023-12-01"
    assert all(set(m) == {"date", "base", "S", "A", "B", "C", "D", "main", "s_d", "n", "changed"} for m in out["monthly"])


def test_same_as_research_path(runs):
    """The views emitted by a backtest (magnitude as the score) and grading scores directly in research give the same
    result: the two paths match."""
    store, ids = runs
    summary = evaluate_run(store.root / "runs" / ids[0], store)  # the first fake backtest scores by roic
    d = load_panel(store)
    want = to_evaluation(evaluate(d, d["roic"]))["summary"]
    assert summary == want


def test_read_scores_only_takes_up_with_magnitude(runs):
    store, ids = runs
    s = read_scores(store.root / "runs" / ids[0])
    assert s["sid"].dtype == "int32" and s["score"].notna().all()
    assert pd.api.types.is_datetime64_any_dtype(s["date"])
    assert not s.duplicated(["date", "sid"]).any()


def test_failed_run_with_few_days(runs):
    store, ids = runs
    summary = evaluate_run(store.root / "runs" / ids[-1], store)   # the last one has only 5 rating dates
    assert summary["main_t"] is None and summary["passed"] is False


def test_empty_run_dir(tmp_path, store):
    (tmp_path / "insights").mkdir()
    with pytest.raises(ValueError):
        evaluate_run(tmp_path, store)
