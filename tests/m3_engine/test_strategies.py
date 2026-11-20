"""两个策略（M3 文档第 10 节）：legacy_stock_grades（兼容层的验收）和 grades_long（以后每日生产跑的）。"""
import difflib
import json
import re
from datetime import date
from pathlib import Path

import pytest

from quantlab.contracts import grades as contract
from quantlab.data import calendar as cal

REPO = Path(__file__).resolve().parents[2]
LEGACY = REPO / "strategies" / "legacy_stock_grades"


def _old_dir() -> Path:
    """旧的 04_stock_grades。legends/ 不进 git：在 .claude/worktrees/ 下的工作区里时去主仓库找。"""
    rel = Path("legends", "qc-lab", "quantconnect", "04_stock_grades")
    roots = [REPO]
    if ".claude" in REPO.parts:
        roots.append(Path(*REPO.parts[:REPO.parts.index(".claude")]))
    return next((r / rel for r in roots if (r / rel).is_dir()), REPO / rel)


OLD = _old_dir()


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


MONTHS = [date(2023, 1, 3), date(2023, 2, 1), date(2023, 3, 1)]


@pytest.mark.parametrize("model", ["1", "2", "3"])
def test_legacy_monthly_backtest(runner, model):
    r, out = runner.run(LEGACY, date(2023, 1, 3), date(2023, 3, 20), params={"model": model},
                        tag=f"legacy-{model}")
    assert r.status == "completed", r.error
    files = sorted(p.name for p in (out.run_dir / "grades").iterdir())
    assert files == [f"{d}.json" for d in MONTHS]                 # 每个评级日都存了（只在每月第一个交易日评级）
    assert r.statistics["评级日"] == "3"
    for d in MONTHS:
        body = json.loads((out.run_dir / "grades" / f"{d}.json").read_text())
        check_payload(body, d.isoformat())
        assert body["model_version"] == f"v{model}" and body["universe"]["name"] == "us_top3000_adv1m"
        assert sum(body["counts"][g] for g in "SABCD") > 50
    if model == "3":
        assert "profit_stability known for" in out.log()


def test_legacy_backtest_selects_monthly(runner):
    """改动 4：回测的选股只在每月第一个交易日跑（probe=1 时每次选股记一行日志）。"""
    r, out = runner.run(LEGACY, date(2023, 1, 3), date(2023, 3, 20), params={"model": "2", "probe": "1"},
                        tag="legacy-select")
    assert r.status == "completed", r.error
    days = re.findall(r"selection (\d{4}-\d{2}-\d{2}):", out.log())
    assert days == [d.isoformat() for d in MONTHS]


def test_legacy_live_day(runner, tmp_path):
    d = cal.next_session(date(2024, 12, 31))
    pub = tmp_path / "pub"
    r, out = runner.run(LEGACY, d, d, params={"model": "2"}, live_mode=True, objects_dir=pub, tag="legacy-live")
    assert r.status == "completed", r.error
    body = json.loads((pub / "stock_grades" / "daily" / f"{d}.json").read_text())
    check_payload(body, d.isoformat())
    assert (pub / "stock_grades" / "latest.json").exists()
    assert "stock_grades/push.json does not exist" in out.log()       # 没有推送地址：只存不推（新平台本来也不推）


def test_legacy_files_unchanged():
    """grades.py 和模型文件和旧文件逐字节相同；main.py 的改动不超过 20%，并在文件头逐条列出。"""
    if not OLD.is_dir():
        pytest.skip("没有 legends/（旧项目不进 git）")
    for name in ("grades.py", "model_v0.py", "model_v1.py", "model_v2.py", "model_v3.py"):
        assert (LEGACY / name).read_bytes() == (OLD / name).read_bytes(), name
    old = (OLD / "main.py").read_text().splitlines()
    new = (LEGACY / "main.py").read_text().splitlines()
    changed = sum(1 for ln in difflib.unified_diff(old, new, lineterm="", n=0)
                  if ln[:1] in "+-" and not ln.startswith(("+++", "---")))
    assert changed / len(old) <= 0.20, f"main.py 改了 {changed} 行（{changed / len(old):.0%}）"
    assert "quant-lab 的改动" in (LEGACY / "main.py").read_text()


def test_legacy_grades_match_contract_copy():
    """策略里的 grades.py 和 quantlab/contracts/grades.py 的代码一样（契约那份只多了文件头的说明）。"""
    mine = (LEGACY / "grades.py").read_text()
    theirs = (REPO / "quantlab" / "contracts" / "grades.py").read_text()
    assert theirs.endswith(mine)


# —— grades_long ——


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
