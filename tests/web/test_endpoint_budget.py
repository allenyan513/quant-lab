"""Console budget per endpoint (#332 item 62, finishing #270 part 2). Slow pages came back about nine times (#130, #210, #213,
#216, #217, #268, #275, #282, #309): a query in a loop, a file fetched from the bucket on every request, a big table read.

The first request to each GET endpoint, with a bucket behind the data directory that records what it is asked, must stay
within tests/perf_budget.json "endpoints":
  sql   SQL statements it runs (an N+1 loop shows up here)
  mb    peak Python memory it allocates (tracemalloc), in MB
and it downloads nothing from the bucket unless "may_download" names it with a reason.
Budgets are counts, set at the measured value + 10%, at least + 1. `UPDATE_BUDGET=1 uv run pytest tests/web/test_endpoint_budget.py`
rewrites them from a run; a raised one needs its reason in the PR (scripts/check_pr.py asks for it)."""
import json
import math
import os
import tracemalloc
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest

from quantlab.data import mirror

from .test_shapes import endpoints

BUDGET_FILE = Path(__file__).resolve().parents[1] / "perf_budget.json"


class _CountingCursor(psycopg.Cursor):
    count = 0

    def execute(self, *a, **kw):
        _CountingCursor.count += 1
        return super().execute(*a, **kw)

    def executemany(self, *a, **kw):
        _CountingCursor.count += 1
        return super().executemany(*a, **kw)


class _RecordingBucket:
    """Stands in for the bucket behind the data directory: serves the local files and records each one asked for."""

    def __init__(self, root: Path):
        self.root, self.asked = Path(root), []

    def read(self, rel: str) -> bytes:
        self.asked.append(rel)
        p = self.root / rel
        if not p.is_file():
            raise FileNotFoundError(rel)
        return p.read_bytes()

    def names(self, prefix: str) -> list[str]:
        self.asked.append(prefix)
        return sorted(p.relative_to(self.root).as_posix() for p in (self.root / prefix).rglob("*") if p.is_file())


def _budget(measured: float) -> int:
    return max(math.ceil(measured * 1.1), math.ceil(measured) + 1)


def measure(world, monkeypatch) -> dict:
    """{endpoint: {"status", "sql", "mb", "downloads"}} for the first request to each GET endpoint."""
    @contextmanager
    def counting():
        with world.connect() as conn:
            conn.cursor_factory = _CountingCursor
            yield conn

    from quantlab.api.internal import results
    from quantlab.engine import registry
    registry._engine_digest.cache_clear()          # a cold instance works the engine fingerprint out on its first strategy page
    results._indexes.clear()                       # and holds no results index yet: a test run just before (test_shapes) would leave
                                                   # it warm for 60 s, and the overview's download would not be seen
    buckets: dict[str, _RecordingBucket] = {}
    monkeypatch.setattr(mirror, "_origin_of", lambda root: buckets.setdefault(str(root), _RecordingBucket(root)))
    client = replace(world, connect=counting).client()
    client.get("/api/features")                    # the pipeline normally fills feature_coverage: warm the database
    out = {}
    tracemalloc.start()
    try:
        for name, path in endpoints(world).items():
            for b in buckets.values():
                b.asked.clear()
            _CountingCursor.count = 0
            tracemalloc.reset_peak()
            base = tracemalloc.get_traced_memory()[0]
            status = client.get(path).status_code
            peak = tracemalloc.get_traced_memory()[1] - base
            out[name] = {"status": status, "sql": _CountingCursor.count, "mb": round(peak / 2 ** 20, 1),
                         "downloads": sorted({a for b in buckets.values() for a in b.asked})}
    finally:
        tracemalloc.stop()
    return out


@pytest.mark.guard
def test_each_endpoint_stays_within_its_budget(world, monkeypatch):
    from quantlab.live import paper
    monkeypatch.setattr(paper, "CLOUD", True)          # the paper endpoints' downloads are the cloud's behaviour (off for now)
    got = measure(world, monkeypatch)
    assert all(g["status"] == 200 for g in got.values()), {k: g["status"] for k, g in got.items() if g["status"] != 200}
    budget = json.loads(BUDGET_FILE.read_text())
    if os.environ.get("UPDATE_BUDGET"):
        budget["endpoints"] = {k: {"sql": _budget(g["sql"]), "mb": _budget(g["mb"]),
                                   "measured": f"sql {g['sql']}, {g['mb']} MB"} for k, g in got.items()}
        BUDGET_FILE.write_text(json.dumps(budget, indent=2, ensure_ascii=False) + "\n")
    limits, may = budget["endpoints"], budget["may_download"]
    missing = sorted(set(got) - set(limits))
    assert not missing, f"no budget for {missing}: UPDATE_BUDGET=1 uv run pytest tests/web/test_endpoint_budget.py"
    over = {k: f"sql {g['sql']} (budget {limits[k]['sql']}), {g['mb']} MB (budget {limits[k]['mb']})"
            for k, g in got.items() if g["sql"] > limits[k]["sql"] or g["mb"] > limits[k]["mb"]}
    assert not over, ("over budget (tests/perf_budget.json). A query in a loop or a big read? If it is really needed, raise "
                      f"the budget with UPDATE_BUDGET=1 and give the reason in the PR: {over}")
    fetched = {k: g["downloads"] for k, g in got.items() if g["downloads"] and k not in may}
    assert not fetched, ("these requests download from the bucket; the console should read Neon or files already local. "
                         f"If it is by design, add the endpoint to may_download with a reason: {fetched}")
    unused = [k for k in may if not got.get(k, {}).get("downloads")]
    assert not unused, f"{unused} no longer download anything: remove them from may_download in tests/perf_budget.json"


def test_the_counters_count(world, monkeypatch):
    """An extra query and a bucket read are seen (so a zero above means zero)."""
    with world.connect() as conn:
        conn.cursor_factory = _CountingCursor
        _CountingCursor.count = 0
        conn.execute("select 1")
        conn.execute("select 2")
    assert _CountingCursor.count == 2
    b = _RecordingBucket(world.root)
    monkeypatch.setattr(mirror, "_origin_of", lambda root: b)
    mirror.fresh_file(world.root, "CURRENT")
    assert b.asked == ["CURRENT"]
