"""算法 grades_long：回测、单日运行、角色和每日网格。"""
import json
from datetime import date

import pytest

from quantlab.contracts import grades as contract
from quantlab.data import calendar as cal


def check_payload(body: dict, as_of: str) -> None:
    """一天的评级内容符合输出格式（contract，schema 2）。"""
    assert body["schema_version"] == 2 and body["as_of"] == as_of
    assert body["grade_cuts"] == list(contract.GRADE_CUTS)
    rows = body["grades"]
    tickers = [r["ticker"] for r in rows]
    assert len(tickers) == len(set(tickers)) == body["universe"]["size"]
    graded = sorted((r for r in rows if r["grade"]), key=lambda r: r["rank"])
    n = len(graded)
    assert [r["rank"] for r in graded] == list(range(1, n + 1))
    for i, r in enumerate(graded):
        assert r["grade"] == contract.GRADES[contract.grade_index(i, n, 2)]
    for r in rows:
        if not r["grade"]:
            assert r["reason"] in contract.REASONS
    counts = {g: sum(r["grade"] == g for r in rows) for g in contract.GRADES}
    assert body["counts"] == {**counts, "ungraded": len(rows) - n}
    assert date.fromisoformat(body["data_through"]) == cal.prev_session(date.fromisoformat(as_of))


def test_grades_long_backtest_and_live(runner, fake_models, tmp_path):
    pub = tmp_path / "pub"
    r, out = runner.run("grades_long", date(2024, 10, 1), date(2025, 1, 2), params={"model": "t1"},
                        objects_dir=pub, tag="gl-bt")
    assert r.status == "completed", r.error
    days = ["2024-10-01", "2024-11-01", "2024-12-02", "2025-01-02"]
    assert sorted(p.stem for p in (out.run_dir / "grades").iterdir()) == days
    for d in days:
        body = json.loads((out.run_dir / "grades" / f"{d}.json").read_text())
        check_payload(body, d)
        assert body["model_version"] == "t1" and "role" not in body
    assert r.statistics["评级日"] == "4" and r.statistics["最近评级日"] == "2025-01-02"
    chart = json.loads((out.run_dir / "charts" / "评级数量.json").read_text())
    assert [p[0] for p in chart["series"]["已评级"]] == days

    live, lout = runner.run("grades_long", date(2025, 1, 2), date(2025, 1, 2), params={"model": "t1"},
                            live_mode=True, objects_dir=pub, tag="gl-live")
    assert live.status == "completed", live.error
    a = json.loads((out.run_dir / "grades" / "2025-01-02.json").read_text())
    b = json.loads((pub / "stock_grades" / "daily" / "2025-01-02.json").read_text())
    a.pop("generated_at"), b.pop("generated_at")
    assert a == b                                                   # 单日运行和回测里同一天：除 generated_at 外相同


def test_grades_long_missing_day_is_error_not_crash(runner, fake_models):
    r, out = runner.run("grades_long", date(2019, 6, 3), date(2019, 7, 1), params={"model": "t1"}, tag="gl-none")
    assert r.status == "completed", r.error
    assert "因子表（grid=M）里没有这一天" in out.log()
    assert not (out.run_dir / "grades").exists()


def test_grades_long_role_and_daily_grid(runner, fake_models):
    r, out = runner.run("grades_long", date(2024, 12, 27), date(2024, 12, 31),
                        params={"model": "t1", "grid": "D", "role": "shadow"}, tag="gl-d")
    assert r.status == "completed", r.error
    files = sorted(p.stem for p in (out.run_dir / "grades").iterdir())
    assert files == ["2024-12-27", "2024-12-30", "2024-12-31"]
    assert json.loads((out.run_dir / "grades" / "2024-12-30.json").read_text())["role"] == "shadow"


@pytest.mark.parametrize(("params", "version"), [({"model": "v4"}, "v4"), ({"model": "v5"}, "v5"), ({}, "v5")])
def test_grades_long_with_real_model(runner, params, version):
    """M2 的 v4、v5 已经在 dev 上：能导入就用真模型跑一次（导入不了跳过，M3 的测试不依赖 M2）。
    不给 model 时用 v5（主模型，Allen 2026-11-19 决定 D1）。"""
    models = pytest.importorskip("quantlab.models")
    try:
        models.get(version)
    except KeyError:
        pytest.skip(f"没有 {version}")
    r, out = runner.run("grades_long", date(2024, 11, 1), date(2024, 12, 2), params=params,
                        tag=f"gl-{version}-{len(params)}")
    assert r.status == "completed", r.error
    body = json.loads((out.run_dir / "grades" / "2024-12-02.json").read_text())
    check_payload(body, "2024-12-02")
    assert body["model_version"] == version
