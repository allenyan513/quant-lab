"""Production has no dev dependencies (#332 item 64). The image installs `uv sync --no-dev` (Dockerfile), so code that leans on a
package only the dev group brings fails online and nowhere else: #250, where pandas' Spearman needed scipy and the daily pipeline's
step failed with ModuleNotFoundError.

Release CI therefore runs the tests without the dev dependencies (only pytest added), and only the tests marked `laptop` with them
(.github/workflows/ci.yml). This test imports every module production can load, so a missing package fails even in a module no
test runs. To try it on a laptop:
    UV_PROJECT_ENVIRONMENT=/tmp/ql-prod uv run --no-dev --with pytest pytest -m "not laptop" tests/test_production_deps.py tests/jobs"""
import importlib
import pkgutil

import quantlab

# Laptop only: charts for research notebooks and reports (matplotlib, a dev dependency). Nothing online imports them.
LAPTOP = ("quantlab.research.plots", "quantlab.research.lab.report")


def test_every_module_imports():
    failed = {}
    for m in pkgutil.walk_packages(quantlab.__path__, "quantlab."):
        if m.name.startswith(LAPTOP) or m.name.endswith("__main__"):
            continue
        try:
            importlib.import_module(m.name)
        except Exception as e:  # noqa: BLE001 - every failure is collected and shown
            failed[m.name] = repr(e)
    assert not failed, ("these modules don't import; online (no dev dependencies) a missing package means a dependency in "
                        f"[project].dependencies, or a laptop-only module listed in LAPTOP: {failed}")
