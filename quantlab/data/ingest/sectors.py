"""Sectors (sectors table): write a row only when the value changes.

The source is the profile's sector and industry. FMP gives only the "current" sector, with no history. So:
- The first time a security's sector is seen, the row's date and known_date use the security's first_date: the current
  value is treated as its value all along.
  This is a known bias (sectors rarely change, and for those that did, history shows the new value), noted in the data
  directory description.
- After that, each time what is seen differs from the stored latest row, add a row, with date and known_date the day it
  was seen.

Call volume: one profile call per security. The daily update rotates: each trading day 1/GROUPS of the securities, one
full pass every GROUPS trading days (about a month).
New securities' profiles were already fetched when matching the list, and are used along the way.
"""
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES

COLUMNS = list(TABLES["sectors"].columns)
GROUPS = 20


def sector_rows(profiles: pd.DataFrame, existing: pd.DataFrame, first_dates: pd.Series, day: date) -> pd.DataFrame:
    """Rows to add to sectors. Pure function.
    profiles: columns sid, sector, industry (as seen this time). existing: the rows these securities already have in the
    sectors table.
    first_dates: sid -> the security's first_date (used the first time it is seen). A profile with both empty does not
    count."""
    p = profiles[["sid", "sector", "industry"]].copy()
    for c in ("sector", "industry"):
        p[c] = p[c].where(p[c].notna() & (p[c].astype(str).str.strip() != ""), None)
    p = p[p["sector"].notna() | p["industry"].notna()].drop_duplicates("sid", keep="last")
    if p.empty:
        return pd.DataFrame(columns=COLUMNS)
    latest = (existing.sort_values("date").drop_duplicates("sid", keep="last").set_index("sid")
              if len(existing) else pd.DataFrame(columns=["sector", "industry"]))
    rows = []
    for r in p.itertuples(index=False):
        if r.sid in latest.index:
            old = latest.loc[r.sid]
            if _same(old["sector"], r.sector) and _same(old["industry"], r.industry):
                continue
            when = pd.Timestamp(day)
        else:
            first = first_dates.get(r.sid)
            when = pd.Timestamp(first) if first is not None and not pd.isna(first) else pd.Timestamp(day)
        rows.append({"sid": int(r.sid), "date": when, "sector": r.sector, "industry": r.industry, "known_date": when})
    return pd.DataFrame(rows, columns=COLUMNS)


def due(sids: list[int], turn: int) -> list[int]:
    return [s for s in sids if s % GROUPS == turn % GROUPS]


def _same(a, b) -> bool:
    a = None if a is None or (isinstance(a, float) and pd.isna(a)) else str(a)
    b = None if b is None or (isinstance(b, float) and pd.isna(b)) else str(b)
    return a == b
