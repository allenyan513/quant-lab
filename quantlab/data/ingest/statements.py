"""Financial statements: when a filing became knowable, and versions.

Point-in-time rules:
- A period's statements become knowable on the first close after the SEC receipt time (US Eastern): received before
  16:00 means that day (if it is a trading day), at 16:00 or later the next trading day (known_session). The source
  reads the receipt time from its own fields (FMP: quantlab/data/providers/fmp/parse.py, with its placeholder times).
- Versions: the first time a period enters the store it is version 1. If the source's numbers later change, append a row with
  version + 1, and known_date is the day we noticed the change.
  Old versions are never deleted or changed. When loading history all statements are version 1: restatements cannot be
  seen in the history of the first load, a known bias.
"""
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data.schemas import STATEMENT_ITEMS, TABLES

COLUMNS = list(TABLES["statements"].columns)


def known_session(accepted_at: datetime) -> date:
    """The first close after the receipt time (US Eastern): if received before 16:00 it is that day (if a trading day),
    otherwise rolled to the next trading day.
    Uses the NYSE calendar, so days outside the data range can be computed too."""
    day = accepted_at.date()
    if accepted_at.time() >= time(16, 0):
        return cal.next_session(day)
    return day if cal.is_session(day) else cal.next_session(day)


def merge_versions(existing: pd.DataFrame, fresh: pd.DataFrame, day: date, tolerance: float = 1e-6) -> pd.DataFrame:
    """Merge newly fetched statements into the existing ones, returning the rows to append. Pure function.

    existing: the rows already in the statements table for these securities (all versions). fresh: the result of
    transform (versions all 1).
    - New period: version 1, known_date as computed by transform.
    - Existing period, where any line item differs from the stored latest version by more than tolerance (relative), or
      one side has a value and the other is null:
      append a row with version + 1, known_date = day (the day we noticed it changed), the rest as newly fetched.
    - Unchanged: not written."""
    if fresh.empty:
        return fresh
    key = ["sid", "freq", "period_end"]
    fresh = fresh.assign(period_end=pd.to_datetime(fresh["period_end"]))
    if existing.empty:
        return fresh.reset_index(drop=True)
    latest = (existing.assign(period_end=pd.to_datetime(existing["period_end"]))
              .sort_values("version").drop_duplicates(key, keep="last"))
    both = fresh.merge(latest[key + ["version", *STATEMENT_ITEMS]], on=key, how="left", suffixes=("", "_old"))
    is_new = both["version_old"].isna()
    new, old = both[STATEMENT_ITEMS].to_numpy(float), both[[f"{c}_old" for c in STATEMENT_ITEMS]].to_numpy(float)
    scale = np.maximum(np.abs(np.nan_to_num(old)), 1.0)
    differ = np.abs(np.nan_to_num(new) - np.nan_to_num(old)) > tolerance * scale
    differ |= np.isnan(new) != np.isnan(old)
    changed = ~is_new.to_numpy() & differ.any(axis=1)
    out = both[is_new.to_numpy() | changed].copy()
    restated = out["version_old"].notna()
    if restated.any():
        out.loc[restated, "version"] = out.loc[restated, "version_old"].astype(int) + 1
        out.loc[restated, "known_date"] = pd.Timestamp(day)
    return out[COLUMNS].reset_index(drop=True)


def overdue(statements: pd.DataFrame, sids: list[int], day: date, days: int = 100) -> list[int]:
    """Which securities should have new statements: the latest period end is more than days days ago, or there is no
    statement at all."""
    latest = pd.to_datetime(statements[statements["freq"] == "Q"].groupby("sid")["period_end"].max())
    cut = pd.Timestamp(day) - timedelta(days=days)
    return [s for s in sids if s not in latest.index or latest[s] < cut]
