"""Company name, sector and market cap shown next to each grade row: the values knowable before the open on grading
day as_of (that is, after the close on the data cutoff day).

Computing it reads the securities, sectors and market cap tables. A cold instance must first download every year of
the market cap table from the bucket, so the daily pipeline computes it right after building the feature table and
stores it in company_snapshots (sql/034), which the console reads directly; for days not in the database (older ones)
the console computes once and stores the result.
A grading day's result never changes: DataPortal(store, as_of=grading day) only sees what was knowable then.
"""
import json
from datetime import date

import pandas as pd

from quantlab.data.portal import DataPortal
from quantlab.data.store import Store


def compute(store: Store, as_of: date) -> dict[str, dict]:
    """ticker -> {name, sector, market_cap}. DataPortal(store, as_of=grading day) sees exactly the data the grades
    used."""
    pt = DataPortal(store, as_of=as_of)
    sec = pt.securities()
    # one ticker may belong to two securities over time (the old one delisted, the ticker reused): put the one still
    # trading last so it overwrites the delisted one
    sec = sec[sec["symbol_pub"].notna()]
    sec = sec.assign(_dead=sec["last_date"].notna()).sort_values("_dead", ascending=False, kind="stable")
    sectors = pt.sectors(sec.index)["sector"] if store.has("sectors") else pd.Series(dtype=object)
    caps = pt.market_cap(sec.index)["market_cap"] if store.has("market_cap") else pd.Series(dtype=float)
    out = {}
    for sid, row in sec.iterrows():
        out[row["symbol_pub"]] = {"name": _plain(row.get("name")), "sector": _plain(sectors.get(sid)),
                                  "market_cap": _plain(caps.get(sid))}
    return out


def save(conn, as_of: date, companies: dict[str, dict]) -> None:
    conn.execute("""
        insert into company_snapshots (as_of, companies) values (%s, %s::jsonb)
        on conflict (as_of) do update set companies = excluded.companies, computed_at = now()""",
                 (as_of, json.dumps(companies, ensure_ascii=False)))


def load(conn, as_of: date) -> dict[str, dict] | None:
    """The stored day; None if not stored."""
    r = conn.execute("select companies from company_snapshots where as_of = %s", (as_of,)).fetchone()
    return None if r is None else r["companies"]


def precompute(conn, store: Store, as_of: date) -> int:
    """Called by the daily pipeline after building the feature table: compute and store this day if not stored yet.
    Returns how many were stored (0 if already there)."""
    if conn.execute("select 1 from company_snapshots where as_of = %s", (as_of,)).fetchone():
        return 0
    got = compute(store, as_of)
    save(conn, as_of, got)
    return len(got)


def _plain(v):
    if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NA:
        return None
    if hasattr(v, "item"):
        v = v.item()
    return None if isinstance(v, float) and v != v else v
