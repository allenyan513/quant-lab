"""每个 GET 接口返回的结构和 tests/web/shapes/ 里的样例对得上（键一样、值的类型一样）。
前端的类型（web/src/api/types.ts）由 web/src/api/shapes.check.ts 拿同一份样例检查。

改了接口的返回值：`UPDATE_SHAPES=1 uv run pytest tests/web/test_shapes.py` 重写样例，再跑 `pnpm typecheck`
看前端的类型要不要跟着改。样例里的列表只留前两个元素。
"""
import json
import os
from pathlib import Path

import pytest

SHAPES = Path(__file__).parent / "shapes"
# 值是"名字 → 值"的映射（键随数据变），只比值的类型，不比键
# summary：实验登记的主要数字，研究、评估、回测统计各放各的键（2026-11-26 登记的策略的回测是 {"statistics": …}）
MAPS = {"counts", "params", "checks", "statistics", "charts", "detail", "series", "security", "by_version", "summary"}


def endpoints(w):
    bt = "20250101T120000-000000"                     # make_runs 的第一个（跑完的）
    study = _study_id(w)
    return {
        "overview": "/api/overview",
        "products": "/api/products",
        "grades_days": "/api/grades/days",
        "grades_day": f"/api/grades/{w.last_day}/v4",
        "grades_compare": "/api/grades/compare",
        "ticker": f"/api/tickers/{_ticker(w)}",
        "models": "/api/models",
        "scores": "/api/scores?product=grades",
        "version_scores": "/api/scores/v4",
        "runs": "/api/runs?limit=5",
        "run": f"/api/runs/{_run_id(w)}",
        "backtests": "/api/backtests",
        "backtest": f"/api/backtests/{bt}",
        "evaluation": f"/api/backtests/{bt}/evaluation",
        "log": f"/api/backtests/{bt}/log?tail=3",
        "charts": f"/api/backtests/{bt}/charts",
        "backtest_insights": f"/api/backtests/{bt}/insights/{_insight_day(w, bt)}",
        "backtest_compare": f"/api/backtests/compare?ids={bt},20250102T120000-000001",
        "strategies": "/api/strategies",
        "factors": "/api/factors",
        "studies": "/api/studies",
        "study": f"/api/studies/{study}",
        "data_tables": "/api/data/tables",
        "data_versions": "/api/data/versions",
        "data_checks": "/api/data/checks",
        "data_blocked": "/api/data/blocked",
        "data_suspects": "/api/data/suspects?kind=cap",
        "data_window": "/api/data/window?kind=cap&sid=5&day=2022-06-01",
        "data_reviews": "/api/data/reviews",
        "data_issues": "/api/data/issues",
        "security": "/api/data/securities/SPY",
        "lab_me": "/api/lab/me",
        "team_strategies": "/api/team/strategies",
        "team_strategy": "/api/team/strategies/news_test",
        "team_curves": "/api/team/strategies/news_test/curves?ids=20250201T120000-news00",
    }


def _ticker(w):
    with w.connect() as conn:
        return conn.execute("select ticker from grades_rows where grade = 'S' limit 1").fetchone()["ticker"]


def _run_id(w):
    with w.connect() as conn:
        return str(conn.execute("select run_id from job_runs where product = 'grades' limit 1").fetchone()["run_id"])


def _study_id(w):
    with w.connect() as conn:
        return conn.execute("select run_id from experiments where kind = 'study' limit 1").fetchone()["run_id"]


def _insight_day(w, bt):
    return sorted((w.root / "runs" / bt / "insights").glob("*.json"))[-1].stem


def trim(v):
    if isinstance(v, dict):
        return {k: trim(x) for k, x in v.items()}
    if isinstance(v, list):
        return [trim(x) for x in v[:2]]
    return v


def kind(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int | float):
        return "number"
    return type(v).__name__


def same_shape(sample, actual, path="$"):
    """sample 和 actual 的结构一样：dict 的键一样（MAPS 里的除外）、值的类型一样；None 和什么都算一样。"""
    if sample is None or actual is None:
        return
    assert kind(sample) == kind(actual), f"{path}：样例是 {kind(sample)}，返回的是 {kind(actual)}"
    if isinstance(sample, dict):
        if path.rsplit(".", 1)[-1] not in MAPS:
            assert set(sample) == set(actual), f"{path}：键不一样，多了 {set(actual) - set(sample)}，少了 {set(sample) - set(actual)}"
        for k in set(sample) & set(actual):
            same_shape(sample[k], actual[k], f"{path}.{k}")
    elif isinstance(sample, list) and sample and actual:
        for i, x in enumerate(actual[:5]):           # [日期, 数值] 这样的对：按位置比
            same_shape(sample[min(i, len(sample) - 1)], x, f"{path}[{i}]")


def test_shapes(world):
    client = world.client()
    update = os.environ.get("UPDATE_SHAPES") == "1"
    SHAPES.mkdir(exist_ok=True)
    for name, path in endpoints(world).items():
        r = client.get(path)
        assert r.status_code == 200, f"{path}：{r.status_code} {r.text[:300]}"
        body = r.json()
        f = SHAPES / f"{name}.json"
        if update:
            f.write_text(json.dumps(trim(body), ensure_ascii=False, indent=1) + "\n")
            continue
        if not f.exists():
            pytest.fail(f"没有样例 {f.name}：UPDATE_SHAPES=1 跑一次生成")
        same_shape(json.loads(f.read_text()), body, name)


def test_every_sample_is_used(world):
    names = set(endpoints(world))
    assert {f.stem for f in SHAPES.glob("*.json")} <= names
