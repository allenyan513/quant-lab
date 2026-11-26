"""The console endpoints do not read the big tables in the data directory ("the console only reads Neon" in .claude/rules/web.md).

When a cold instance touches a table for the first time, it downloads all years of its files from the bucket (prices 269 MB, market cap 161 MB, a year of the feature table about 220 MB).
On 2026-11-25 the review page, the factor library page and the rating-day page took ten to dozens of seconds to open because of this. Numbers that need these tables
are computed by the daily pipeline and stored in Neon (data_flags, company_snapshots, factor_coverage), and the endpoints read them directly.

Here we first store what the pipeline would store, then call every console GET endpoint one by one (the same list as test_shapes.py) and record which big tables each endpoint touched.
"""
import pytest

from quantlab.data.store import Store
from quantlab.factors import coverage
from quantlab.sweetvaluelab import companies

from .test_shapes import endpoints

HEAVY = {"prices_daily", "market_cap", "features", "statements"}
# details of one security: viewing this security's raw prices and market caps still reads big tables. To make it fast later, storage must download only the years it uses
DRILLDOWN = {"data_window", "security"}


@pytest.fixture
def touched(monkeypatch):
    """Record which tables of the data directory were touched this time (every file goes through Store._local: look locally, download if missing)."""
    seen: set[str] = set()
    real = Store._local

    def spy(self, entry):
        parts = entry["path"].split("/")
        if len(parts) > 1:
            seen.add(parts[1])
        return real(self, entry)

    monkeypatch.setattr(Store, "_local", spy)
    return seen


def test_console_endpoints_do_not_read_heavy_tables(fresh, touched):
    from quantlab.data import quality
    with fresh.connect() as conn:                       # the few things the daily pipeline stores
        quality.precompute_flags(conn, fresh.store)
        companies.precompute(conn, fresh.store, fresh.last_day)
        coverage.precompute(conn, fresh.store, fresh.last_day)
    client = fresh.client()
    bad = {}
    for name, path in endpoints(fresh).items():
        touched.clear()
        r = client.get(path)
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text[:200]}"
        heavy = touched & HEAVY
        if heavy and name not in DRILLDOWN:
            bad[path] = sorted(heavy)
    assert bad == {}, f"these endpoints read big tables (a cold instance would first download all their years); change them to read what the pipeline stored in Neon: {bad}"
