"""Backtest budget (#332 item 63, #274). A backtest that reads far more than it needs only shows on real data, as hours or a
crash: #320 (training_data peaked at 10.4 GB), #116. Here a fixed backtest on the fake data counts what it reads and how much
memory it takes, which do not jitter like seconds do:
  reads   Store.read / Store.sql calls (a read inside a loop over days shows up here)
  rows    rows those calls returned
  mb      peak Python memory (tracemalloc), in MB
within tests/perf_budget.json "backtests". Budgets are the measured value + 10%, at least + 1; `UPDATE_BUDGET=1 uv run pytest
tests/engine/test_backtest_budget.py` rewrites them from a run, and a raised one needs its reason in the PR (scripts/check_pr.py)."""
import importlib
import json
import math
import os
import tracemalloc
from pathlib import Path

import pytest
from test_every_strategy import DEFAULT, NEEDS_DEV, RUNS

from quantlab.data.store import Store
from quantlab.engine.api import STRATEGIES

BUDGET_FILE = Path(__file__).resolve().parents[1] / "perf_budget.json"
# the daily strategy (features, a frozen model, the framework) and the one that trains (training_data: the #320 case)
MEASURED = ("long_12m", "short_7d_wf")


def _budget(measured: float) -> int:
    return max(math.ceil(measured * 1.1), math.ceil(measured) + 1)


def measure(runner, name, monkeypatch) -> dict:
    counts = {"reads": 0, "rows": 0}

    def counting(method):
        def wrapped(self, *a, **kw):
            out = method(self, *a, **kw)
            counts["reads"] += 1
            counts["rows"] += len(out)
            return out
        return wrapped

    for m in ("read", "sql"):
        monkeypatch.setattr(Store, m, counting(getattr(Store, m)))
    start, end, params = RUNS.get(name, DEFAULT)
    for library in ("lightgbm", "sklearn"):   # imported before measuring: their import is not the backtest's reading (lightgbm
        try:                                  # pulls in scikit-learn when it is installed, about 85 MB, 2026-12-03)
            importlib.import_module(library)
        except ImportError:
            pass
    tracemalloc.start()
    try:
        r, _ = runner.run(STRATEGIES / name, start, end, params=params, tag=f"budget-{name}")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert r.status == "completed", r.error
    return {**counts, "mb": round(peak / 2 ** 20, 1)}


@pytest.mark.slow
@pytest.mark.parametrize("name", [pytest.param(n, marks=pytest.mark.laptop) if n in NEEDS_DEV else n for n in MEASURED])
def test_backtest_stays_within_its_budget(name, runner, monkeypatch):
    got = measure(runner, name, monkeypatch)
    budget = json.loads(BUDGET_FILE.read_text())
    if os.environ.get("UPDATE_BUDGET"):
        budget.setdefault("backtests", {})[name] = {**{k: _budget(v) for k, v in got.items()},
                                                    "measured": f"{got['reads']} reads, {got['rows']} rows, {got['mb']} MB"}
        BUDGET_FILE.write_text(json.dumps(budget, indent=2, ensure_ascii=False) + "\n")
    limit = budget.get("backtests", {}).get(name)
    assert limit, f"no budget for {name}: UPDATE_BUDGET=1 uv run pytest tests/engine/test_backtest_budget.py"
    over = {k: f"{v} (budget {limit[k]})" for k, v in got.items() if v > limit[k]}
    assert not over, (f"{name} is over its backtest budget (tests/perf_budget.json): {over}. A read inside a loop, or a whole "
                      "table where a few days would do? If it is really needed, raise it with UPDATE_BUDGET=1 and say why in the PR")
