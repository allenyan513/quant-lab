"""评估器（M2 文档 6.4 节）：make_runs 造的回测目录 → evaluation.json（契约 K12）。"""
import json

import pandas as pd
import pytest

from quantlab.research.evaluate import evaluate_run, read_grades
from quantlab.research.grading import evaluate, to_evaluation
from quantlab.research.panel import load_panel
from quantlab.testing.fixtures import make_runs


@pytest.fixture
def runs(fresh_store):
    return fresh_store, make_runs(fresh_store, n=3)


def test_evaluate_run_writes_k12(runs):
    store, ids = runs
    run_dir = store.root / "runs" / ids[0]
    (run_dir / "evaluation.json").unlink()                       # 假数据自带一个编的，删掉重算
    summary = evaluate_run(run_dir, store)
    out = json.loads((run_dir / "evaluation.json").read_text())
    assert out["summary"] == summary
    assert out["horizon"] == 12 and out["grid"] == "M"
    assert set(summary) >= {"main", "main_t", "main_2008_2020", "main_2021", "s_d", "s_d_t", "ex_s_t", "changed",
                            "coverage", "passed", "checks"}
    assert out["monthly"][0]["date"] == "2020-01-02" and out["monthly"][-1]["date"] == "2023-12-01"
    assert all(set(m) == {"date", "base", "S", "A", "B", "C", "D", "main", "s_d", "n", "changed"} for m in out["monthly"])


def test_same_as_research_path(runs):
    """回测的评级（网站契约的整数分档）和研究里直接给分数分档，结果一样：两条路径对得上。"""
    store, ids = runs
    summary = evaluate_run(store.root / "runs" / ids[0], store)  # 第一个假回测按 roic 打分
    d = load_panel(store)
    want = to_evaluation(evaluate(d, d["roic"]))["summary"]
    assert summary == want


def test_read_grades_maps_symbols(runs):
    store, ids = runs
    g = read_grades(store.root / "runs" / ids[0], store)
    assert g["sid"].dtype == "int32" and g["grade"].dropna().isin([0, 1, 2, 3, 4]).all()
    one = g[g["date"] == g["date"].min()]
    assert (one["grade"] == 0).sum() / one["grade"].notna().sum() == pytest.approx(0.1, abs=0.02)   # S 是 10%
    assert pd.api.types.is_datetime64_any_dtype(g["date"])


def test_failed_run_with_few_days(runs):
    store, ids = runs
    summary = evaluate_run(store.root / "runs" / ids[-1], store)   # 最后一个只有 5 个评级日
    assert summary["main_t"] is None and summary["passed"] is False


def test_empty_run_dir(tmp_path, store):
    (tmp_path / "grades").mkdir()
    with pytest.raises(ValueError):
        evaluate_run(tmp_path, store)
