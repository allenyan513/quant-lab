"""Feature coverage: on the latest monthly rating date, the share (%) of the stock pool where each feature is not empty.

Computing it means reading the features table, and a cold instance must first download a whole year of the features table
from the bucket, so the daily pipeline computes it as soon as the features table is built,
stores it in the database table feature_coverage (sql/035, renamed from factor_coverage in 047), and the console feature library page reads it directly; when
the database has no rows at all, the console computes it once and stores it.

DataPortal is imported inside compute(): latest() and save() are plain SQL, and the console imports this module at startup (issue #268).
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import TYPE_CHECKING

from quantlab.data import calendar as cal

if TYPE_CHECKING:
    from quantlab.data.store import Store


def compute(store: Store, grid: str = "M", as_of: date | None = None) -> tuple[date | None, dict[str, float]]:
    """(rating date, {feature: coverage %}). (None, {}) when there is no features table yet.
    as_of=None: the latest rating date in the features table (searching back from the latest year).
    as_of given (the pipeline just built that day): the first trading day of the month containing as_of, or of the
    previous month if not found (the monthly row), reading only that year's features table."""
    if not store.has("features"):
        return None, {}
    from quantlab.data.portal import DataPortal
    if as_of is None:
        f = DataPortal(store).features(grid=grid)
    else:
        p = DataPortal(store, as_of=as_of)
        f = p.features(on=as_of, grid="D") if grid == "D" else None
        if f is None:
            for month in (as_of.replace(day=1), (as_of.replace(day=1) - timedelta(days=1)).replace(day=1)):
                first = cal.sessions_between(month, month + timedelta(days=10))[0]
                f = p.features(on=first, grid="M")
                if len(f):
                    break
    if f.empty:
        return None, {}
    on = f["date"].iloc[0].date()
    return on, {c: round(100 * float(f[c].notna().mean()), 1) for c in f.columns if f[c].dtype.kind == "f"}


def save(conn, on: date, coverage: dict[str, float], grid: str = "M") -> None:
    conn.execute("""
        insert into feature_coverage (date, grid, coverage) values (%s, %s, %s::jsonb)
        on conflict (date, grid) do update set coverage = excluded.coverage, computed_at = now()""",
                 (on, grid, json.dumps(coverage)))


def latest(conn, grid: str = "M") -> tuple[date | None, dict[str, float]] | None:
    """The latest row in the database (rating date, coverage); None if there are no rows."""
    r = conn.execute("select date, coverage from feature_coverage where grid = %s order by date desc limit 1",
                     (grid,)).fetchone()
    return None if r is None else (r["date"], r["coverage"])


def precompute(conn, store: Store, as_of: date | None = None, grid: str = "M") -> int:
    """Called after the daily pipeline builds the features table for as_of: compute and store the coverage of the latest
    monthly rating date at that time. Returns how many features were stored;
    0 if there is no features table yet, or the database already has the same result for that day."""
    on, cov = compute(store, grid, as_of)
    if on is None:
        return 0
    r = conn.execute("select coverage from feature_coverage where date = %s and grid = %s", (on, grid)).fetchone()
    if r is not None and r["coverage"] == cov:
        return 0
    save(conn, on, cov, grid)
    return len(cov)
