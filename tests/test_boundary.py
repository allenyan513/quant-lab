"""平台和评级的边界（2026-11-26）：quant-lab 是通用的量化平台，评级（分五档、发布、/v1、和网站的约定）都在
quantlab/sweetvaluelab/，要整个交给 quant-trading。

平台的代码只在下面这些"接线点"碰它；交接完，删掉这个目录，再把这些接线点改掉（每一处旁边写了它接的是什么）。
新代码不要再加接线点：要用评级的东西，就写进 quantlab/sweetvaluelab/；平台要对外给东西，走每天的结果（quantlab/outputs.py）。
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SVL = "quantlab.sweetvaluelab"

WIRING = {
    "quantlab/cli.py": "ql grades、ql versions 两组命令",
    "quantlab/core/cli.py": "ql fixtures seed：往本机的库里造假的评级",
    "quantlab/api/app.py": "挂 /v1、/v1/short",
    "quantlab/api/internal/__init__.py": "挂后台的评级、版本和成绩接口；版本管理报错转成 400",
    "quantlab/api/internal/overview.py": "总览：两个评级产品今天发布了没有",
    "quantlab/api/internal/runs.py": "运行记录按评级产品筛",
    "quantlab/api/internal/backtests.py": "回测按评级产品筛（登记表里的 algorithms）",
    "quantlab/api/internal/research.py": "研究按评级产品归类（登记表里的 studies）",
    "quantlab/api/internal/dev.py": "本地开发的假世界：造评级、算版本的成绩",
    "quantlab/jobs/daily.py": "流水线的评级发布那几步（要求按时发布的产品）",
    "quantlab/jobs/steps.py": "流水线的真实现：评级的 plan、run_model、公司信息、版本的成绩",
    "quantlab/jobs/schedule.py": "数据卡住以后哪几天的评级要手动补跑",
    "quantlab/jobs/http.py": "/tasks/watchdog：评级的截止检查",
    "quantlab/jobs/cli.py": "ql job watchdog",
}


def _imports_svl(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name == SVL or a.name.startswith(SVL + ".") for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module == SVL or node.module.startswith(SVL + "."):
                return True
            if node.module == "quantlab" and any(a.name == "sweetvaluelab" for a in node.names):
                return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith(SVL):
            return True                                   # 按名字导入的（quantlab/cli.py 的 SUBCOMMANDS）
    return False


def _platform_files():
    for root in ("quantlab", "strategies"):
        for p in sorted((ROOT / root).rglob("*.py")):
            rel = p.relative_to(ROOT).as_posix()
            if not rel.startswith("quantlab/sweetvaluelab/"):
                yield rel, p


def test_platform_touches_the_ratings_only_at_the_wiring_points():
    found = {rel for rel, p in _platform_files() if _imports_svl(p)}
    extra = found - set(WIRING)
    assert not extra, f"这些平台的文件导入了 {SVL}，不在接线点名单里：{sorted(extra)}。评级的东西写进 quantlab/sweetvaluelab/"
    stale = set(WIRING) - found
    assert not stale, f"这些接线点已经不碰评级了，从 WIRING 里删掉：{sorted(stale)}"


def test_strategies_and_engine_know_nothing_about_ratings():
    """策略、引擎、因子、数据、模型、每天的结果：一处都不碰评级。"""
    for rel, p in _platform_files():
        if rel.startswith(("strategies/", "quantlab/engine/", "quantlab/factors/", "quantlab/data/", "quantlab/models/",
                           "quantlab/research/", "quantlab/testing/", "quantlab/contracts/")) or rel == "quantlab/outputs.py":
            assert not _imports_svl(p), rel


def test_reserved_strategy_names_are_the_rating_products():
    from quantlab.engine.registry import RESERVED
    from quantlab.sweetvaluelab import products
    assert set(RESERVED) == set(products.keys())
