"""Stock pool and features table.

        build_features(portal, dates, grid, names)  compute the features table for these rating dates (columns match the features table)
        write_features(store, df, note)             merge into the features table (by primary key) and commit
        feature_names()                              all registered features
        month_starts(portal, first, last)           first trading day of each month (monthly grid)

For each rating date D, portal.at(D) (00:00 of D) is used internally, so only data up to the D-1 close is used; the
as_of of the portal passed in
does not affect the result.

Note: when names computes only some features, the result cannot go straight to write_features: append overwrites whole
rows by primary key and would blank the feature columns not computed.
ql admin features build --only first reads the existing rows, joins the new columns onto them, and then writes (see
merge_existing).
"""
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Literal

import numpy as np
import pandas as pd

from quantlab.contracts.schemas import FEATURE_BASE, STATEMENT_ITEMS
from quantlab.data import calendar as cal
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

from . import fundamental, price, technical  # noqa: F401  importing registers the features
from .registry import FEATURES, Inputs
from .universe import NAME as UNIVERSE_NAME
from .universe import universe

FX_MAX_AGE_DAYS = 10                  # look back at most 10 days for an FX rate (same as market cap)
NOT_MONEY = {"shares_diluted"}        # statement items that are not money amounts, not converted

__all__ = ["UNIVERSE_NAME", "build_features", "write_features", "feature_names", "month_starts", "inputs",
           "merge_existing", "with_month_rows"]


def feature_names() -> list[str]:
    """All registered features, in registration order."""
    return list(FEATURES)


def inputs(portal: DataPortal, on: date, names: Sequence[str] | None = None) -> Inputs:
    """Inputs for rating date on: the stock pool, plus the statements and daily bars the features in names need. Shared
    by build_features and tests."""
    names = _check_names(names)
    p = portal.at(on)
    base = universe(p, on)
    need_q = max((FEATURES[n].quarters for n in names), default=0)
    need_bars = max((FEATURES[n].bars for n in names), default=0)
    q = _to_usd(p, _with_currency(p, p.statements(base.index, "Q", last=need_q))) if need_q else None
    close = None
    if need_bars:
        first = p.session_offset(p.visible_through, -(need_bars - 1)) if need_bars > 1 else p.visible_through
        # Keep only trading-day rows: price features take the "N-th from last" bar, and non-trading-day rows mixed into
        # the data (e.g. crypto quotes) would shift the positions
        days = pd.DatetimeIndex(pd.to_datetime(p.sessions(first, p.visible_through)))
        close = p.price_matrix("close", first=first, adjust="total").reindex(index=days, columns=base.index)
    return Inputs(on, base, q, close, _dollar_volume(p, base, max((FEATURES[n].volume_bars for n in names), default=0)))


def _dollar_volume(p: DataPortal, base: pd.DataFrame, bars: int) -> pd.DataFrame | None:
    """Turnover for each of the last `bars` trading days: only split-adjusted close x volume (the two adjustments
    cancel, giving the real turnover of the day).
    Days without daily bars are empty; days with bars but no trading are 0."""
    if not bars:
        return None
    first = p.session_offset(p.visible_through, -(bars - 1)) if bars > 1 else p.visible_through
    days = pd.DatetimeIndex(pd.to_datetime(p.sessions(first, p.visible_through)))
    px = p.prices(None, ("close", "volume"), first, adjust="split")
    return (px["close"] * px["volume"]).unstack("sid").reindex(index=days, columns=base.index)


def build_features(portal: DataPortal, dates: Sequence[date], grid: Literal["M", "D"] = "D",
                   names: Sequence[str] | None = None) -> pd.DataFrame:
    """Compute the features table for these rating dates, with columns matching the features table. names=None computes
    all registered features.
    dates must be trading days and no later than the next trading day after the last day of data."""
    if grid not in ("M", "D"):
        raise ValueError(f"grid={grid!r}: must be M or D")
    names = _check_names(names)
    last_data = portal.at(None).visible_through
    limit = portal.session_offset(last_data, 1)
    out = []
    for on in sorted(set(dates)):
        if on > limit:
            raise ValueError(f"Grading day {on} is after {limit}, the trading day after the last data day ({last_data}): its data is not in yet")
        if not cal.is_session(on):
            raise ValueError(f"Grading day {on} is not a trading day")
        x = inputs(portal, on, names)
        row = x.base.copy()
        row["stmt_age_days"] = x.age_days().round().astype("Int32") if x.q is not None else pd.NA
        for n in names:
            v = pd.Series(FEATURES[n].func(x), dtype="float64").reindex(row.index)
            row[n] = v.replace([np.inf, -np.inf], np.nan)
        row["date"] = pd.Timestamp(on)
        row["grid"] = grid
        row["known_date"] = pd.Timestamp(portal.at(on).visible_through)
        out.append(row.rename_axis("sid").reset_index())
    cols = FEATURE_BASE + names
    if not out:
        return pd.DataFrame({c: [] for c in cols})
    df = pd.concat(out, ignore_index=True)
    df["sid"] = df["sid"].astype("int32")
    df["universe_rank"] = df["universe_rank"].astype("Int32")
    df["stmt_age_days"] = df["stmt_age_days"].astype("Int32")
    df["in_universe"] = df["in_universe"].astype(bool)
    df["date"] = df["date"].astype("datetime64[ns]")
    df["known_date"] = df["known_date"].astype("datetime64[ns]")
    return df[cols]


def with_month_rows(portal: DataPortal, df: pd.DataFrame) -> pd.DataFrame:
    """Copy the grid D rows that fall on the first trading day of a month, label the copies grid M, and append them.
    The monthly grid is no longer computed separately (2026-11-22): what is computed on the same day is identical, grid
    is only a label. The daily pipeline and ql admin features build
    both call this when writing the daily grid, so the monthly grid follows the daily grid and never breaks."""
    d = df[df["grid"] == "D"]
    if d.empty:
        return df
    days = pd.to_datetime(d["date"])
    starts = {pd.Timestamp(x) for x in month_starts(portal, days.min().date(), days.max().date())}
    month = d[days.isin(starts)].assign(grid="M")
    return pd.concat([df, month], ignore_index=True) if len(month) else df


def write_features(store: Store, df: pd.DataFrame, note: str = "") -> str:
    """Merge the features table into features (by primary key sid, date, grid; new rows overwrite old), commit, return the
    new version name."""
    if df.empty:
        raise ValueError("The features table is empty: nothing to write")
    d = pd.to_datetime(df["date"])
    txn = store.begin(note or f"features {d.min().date()}..{d.max().date()} ({', '.join(sorted(df['grid'].unique()))})")
    try:
        txn.append("features", df)
        return txn.commit()
    except BaseException:
        txn.abort()
        raise


def merge_existing(portal: DataPortal, df: pd.DataFrame) -> pd.DataFrame:
    """Take a result with only some features computed and join the other feature columns already in the table, giving
    whole rows that can be written directly.
    Existing rows are matched on (sid, date, grid); unmatched rows (securities newly in the candidates) get empty values
    for the other features."""
    full = portal.at(None)
    keep = []
    for (on, grid), part in df.groupby(["date", "grid"], sort=True):
        old = full.features(on=pd.Timestamp(on).date(), grid=grid, only_universe=False)
        others = [c for c in old.columns if c not in FEATURE_BASE and c not in part.columns]
        keep.append(part.join(old[others], on="sid") if others else part)
    return pd.concat(keep, ignore_index=True) if keep else df


def month_starts(portal: DataPortal, first: date, last: date) -> list[date]:
    """The first trading day of each month between first and last (both inclusive). If first falls mid-month, that month
    does not count (its first trading day is before first).
    Within the data range uses the trading days in the data; after it (the future) uses the NYSE calendar."""
    full = portal.at(None)
    days = full.sessions(first, last)
    if last > full.visible_through:
        days = days + cal.sessions_between(max(first, cal.next_session(full.visible_through)), last)
    out = []
    for d in days:
        prev = full.session_offset(d, -1)
        if (prev.year, prev.month) != (d.year, d.month):
            out.append(d)
    return out


def _with_currency(p: DataPortal, q: pd.DataFrame) -> pd.DataFrame:
    """Add the statement currency (currency) to each period of the statements. The return of DataPortal.statements has
    no such column,
    so read it once more under the same point-in-time rules: for each report period take the currency of the latest
    visible version."""
    if q.empty:
        return q.assign(currency=pd.Series(dtype="object"))
    cur = p.table("statements", ["sid", "period_end", "version", "currency"],
                  where="freq = 'Q' and sid in (select unnest(?::integer[]))", params=[[int(s) for s in q["sid"].unique()]])
    cur = cur.sort_values("version").drop_duplicates(["sid", "period_end"], keep="last")[["sid", "period_end", "currency"]]
    return q.merge(cur, on=["sid", "period_end"], how="left")


def _to_usd(p: DataPortal, q: pd.DataFrame) -> pd.DataFrame:
    """Convert the money items of the statements to USD: always at the latest rate on or before day D-1 (looking back at
    most 10 days), USD is 1.
    All quarters of one company are multiplied by the same number, so ratio features of single-currency companies are
    unchanged; companies that changed currency can only be computed together after conversion.
    No rate found: the amount becomes null and fundamental features are empty. Adds a usd_rate column (which rate was
    used)."""
    rates = fx_rates(p)
    rate = q["currency"].map(rates).astype("float64")
    rate[q["currency"] == "USD"] = 1.0
    money = [c for c in STATEMENT_ITEMS if c in q.columns and c not in NOT_MONEY]
    q = q.copy()
    q[money] = q[money].mul(rate, axis=0)
    q["usd_rate"] = rate
    return q


def fx_rates(p: DataPortal) -> pd.Series:
    """For each currency, the latest rate on or before p.visible_through (value of 1 unit in USD), ignoring rates older
    than 10 days. USD not included."""
    vt = p.visible_through
    fx = p.table("fx_daily", ["currency", "date", "usd_per_unit"], where="date >= ? and date <= ?",
                 params=[vt - timedelta(days=FX_MAX_AGE_DAYS), vt])
    if fx.empty:
        return pd.Series(dtype="float64")
    return fx.sort_values("date").groupby("currency")["usd_per_unit"].last()


def _check_names(names: Sequence[str] | None) -> list[str]:
    names = list(FEATURES) if names is None else list(dict.fromkeys(names))
    unknown = [n for n in names if n not in FEATURES]
    if unknown:
        raise KeyError(f"These features are not registered: {unknown}; registered: {list(FEATURES)}")
    return names
