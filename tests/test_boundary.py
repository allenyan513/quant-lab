"""The boundary between the platform and the grades (2026-11-26): quant-lab is a general quant platform; the grades (five tiers, publishing, /v1, the agreement with the website) all live in
quantlab/sweetvaluelab/, which is to be handed over entirely to quant-trading.

Platform code touches it only at the "wiring points" below; after the handover, delete that directory and change these wiring points (each one says what it connects to).
Do not add new wiring points: anything that needs grades goes into quantlab/sweetvaluelab/; for the platform to give something to the outside, use the daily results (quantlab/outputs.py).
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SVL = "quantlab.sweetvaluelab"

WIRING = {
    "quantlab/cli.py": "the ql grades and ql versions command groups",
    "quantlab/core/cli.py": "ql fixtures seed: make fake grades in the local database",
    "quantlab/api/app.py": "mounts /v1 and /v1/short",
    "quantlab/api/internal/__init__.py": "mounts the console's grade, version and score endpoints; version-management errors become 400",
    "quantlab/api/internal/overview.py": "overview: whether the two grade products published today",
    "quantlab/api/internal/runs.py": "run records filtered by grade product",
    "quantlab/api/internal/backtests.py": "backtests filtered by grade product (algorithms in the registry table)",
    "quantlab/api/internal/research.py": "studies grouped by grade product (studies in the registry table)",
    "quantlab/api/internal/dev.py": "the fake world of local development: make grades, compute version scores",
    "quantlab/jobs/daily.py": "the grade publishing steps of the pipeline (products required to publish on time)",
    "quantlab/jobs/steps.py": "the real implementation of the pipeline: grade plan, run_model, company info, version scores",
    "quantlab/jobs/schedule.py": "which days' grades need a manual rerun after the data is stuck",
    "quantlab/jobs/http.py": "/tasks/watchdog: the grade deadline check",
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
            return True                                   # imported by name (SUBCOMMANDS in quantlab/cli.py)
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
    assert not extra, f"these platform files import {SVL} and are not in the wiring list: {sorted(extra)}. Put grade code in quantlab/sweetvaluelab/"
    stale = set(WIRING) - found
    assert not stale, f"these wiring points no longer touch the grades, remove them from WIRING: {sorted(stale)}"


def test_strategies_and_engine_know_nothing_about_ratings():
    """Strategies, engine, factors, data, models, daily results: none of them touches the grades."""
    for rel, p in _platform_files():
        if rel.startswith(("strategies/", "quantlab/engine/", "quantlab/factors/", "quantlab/data/", "quantlab/models/",
                           "quantlab/research/", "quantlab/testing/", "quantlab/contracts/")) or rel == "quantlab/outputs.py":
            assert not _imports_svl(p), rel


def test_reserved_strategy_names_are_the_rating_products():
    from quantlab.engine.registry import RESERVED
    from quantlab.sweetvaluelab import products
    assert set(RESERVED) == set(products.keys())
