"""Module budget (issues #268, #270): starting the service and the first request to each console endpoint must not load the data libraries.

They cost about 4.4 s of a cold Cloud Run start on 2026-11-27 (pandas 1.65 s, pyarrow 0.93, duckdb 0.70, numpy 0.68, exchange_calendars 0.56,
jwt 0.37), while the console mostly reads Neon. Budgets and the endpoints allowed to load them: tests/perf_budget.json.
Each check runs in a fresh interpreter (web/probe_modules.py), since the other tests have already imported pandas.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from .test_shapes import endpoints

TESTS = Path(__file__).resolve().parents[1]
BUDGET = json.loads((TESTS / "perf_budget.json").read_text())


def probe(*args: str) -> dict:
    out = subprocess.run([sys.executable, "-m", "web.probe_modules", *args], capture_output=True, text=True, cwd=TESTS)
    assert out.returncode == 0, out.stderr[-3000:]
    return json.loads(out.stdout)


def test_starting_the_service(tmp_path):
    got = probe("startup", str(tmp_path))
    budget = BUDGET["startup_modules"]["budget"]
    assert got["heavy"] == [], f"starting the service (create_app + /health) loaded {got['heavy']}: import them inside the functions that use them"
    assert got["modules"] <= budget, (f"starting the service loaded {got['modules']} modules, budget {budget} (tests/perf_budget.json). "
                                      "Find what new import came in; if it's needed, re-measure and reset the budget with a reason in the PR")


@pytest.mark.guard
def test_first_request_to_each_endpoint(world):
    world.client().get("/api/features")       # the pipeline normally fills feature_coverage; warm the database, not the process
    allowed = BUDGET["may_load_heavy"]
    every = endpoints(world)
    args = (str(world.root), world.url, str(world.last_day))
    # all the others in one process; each allowed one in its own, since once one has loaded pandas the requests after it can't be judged
    got = probe("api", *args, json.dumps({k: v for k, v in every.items() if k not in allowed}))
    for k in allowed:
        got |= probe("api", *args, json.dumps({k: every[k]}))
    assert all(g["status"] == 200 for g in got.values()), {k: g["status"] for k, g in got.items() if g["status"] != 200}
    bad = {k: g["heavy"] for k, g in got.items() if g["heavy"] and k not in allowed}
    assert not bad, (f"these endpoints' first request loaded data libraries: {bad}. Import them inside the function that needs them, or, if the "
                     "endpoint really reads big tables, add it to may_load_heavy in tests/perf_budget.json with a reason")
    unused = [k for k in allowed if not got[k]["heavy"]]
    assert not unused, f"{unused} no longer load data libraries: remove them from may_load_heavy in tests/perf_budget.json"
