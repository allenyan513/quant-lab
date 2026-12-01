"""Panel and answers.

Panel = one row per security in the stock pool on each rating date: the columns of the features table (features,
stock-pool columns), plus the "answers":
        ret_<h>m      total return (fully adjusted) from the rating-date close to the close h months later, capped at +1,000% x h
        spy_<h>m      total return of SPY over the same span
    excess_<h>m   ret − spy
        beat_<h>m     1 if it beat SPY, 0 if not, empty if there is no answer
        period        "2008-2020" or "2021+"

This is one of the few places in the platform allowed to look at the future: the answers need prices after the rating
date, so it uses DataPortal(store, as_of=None).

How it maps to the old ruler (load_panel in legends/qc-lab/quantconnect/00_research/grading.py):
- The old one was assembled from several monthly tables of the QC data warehouse; the new one reads the features table
  and the daily bars directly.
- The old month (integer month) is date (rating date) here; "next month" becomes "the next rating date".
- "h months later": on the monthly grid it is the first trading day of the month h months later; on the daily grid it is
  21 x h trading days later.
- Returns are counted from the close of the rating date itself. This matches the old ruler (which used the "close of the
  first trading day of each month").
- Delisting: the price stays at the last close (ffill), no extra -100%.
"""
from collections.abc import Sequence
from datetime import date

import numpy as np
import pandas as pd

from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

STUDY_START = date(2008, 1, 1)
SPLIT = date(2021, 1, 1)             # two segments: 2008-2020, 2021 to now
MONTHLY_CAP = 10.0                   # a month's return counts at most +1,000%
BENCHMARK = "SPY"
DAYS_PER_MONTH = 21
PERIODS = ("2008-2020", "2021+")


def answer_cols(horizon: int = 12) -> tuple[str, str]:
    """Names of the (beat, excess) columns: by default beat_12m, excess_12m."""
    return f"beat_{horizon}m", f"excess_{horizon}m"


def model_scores(d: pd.DataFrame, version: str) -> pd.Series:
    """Apply the model's score to the panel: for each rating date hand that day's rows (index replaced with sid) to
    models.get(version).score,
    and the result is aligned to the rows of d. The panel only has stock-pool rows, the same as what the model gets in
    the daily rating."""
    from quantlab import models

    m = models.get(version)
    parts = [m.score(g.set_index("sid"))[0].set_axis(g.index) for _, g in d.groupby("date", sort=False)]
    return (pd.concat(parts) if parts else pd.Series(dtype="float64")).reindex(d.index).astype("float64")


def load_panel(store: Store, horizons: Sequence[int] = (12,), grid: str = "M", first: date = STUDY_START,
               columns: Sequence[str] | None = None, last: date | None = None) -> pd.DataFrame:
    """One row per security in the stock pool on each rating date: the features columns, the answers for each horizon,
    period.
    columns only restricts which features columns are read (sid, date, symbol, adv_60d are always included).
    Keeps only rows with an answer for at least one horizon; for a horizon that has not matured yet, its columns are
    empty."""
    horizons = sorted(set(int(h) for h in horizons))
    if not horizons:
        raise ValueError("Give at least one horizon")
    portal = DataPortal(store, as_of=None)                          # everything visible: the answers need the future
    need = None if columns is None else list(dict.fromkeys(["sid", "date", "grid", "symbol", "adv_60d", *columns]))
    where, params = "grid = ? and in_universe and date >= ?", [grid, first]
    if last is not None:
        where += " and date <= ?"
        params.append(last)
    f = portal.table("features", need, where=where, params=params, order="date, sid")
    if f.empty:
        return _with_period(_empty_answers(f, horizons))
    dates = sorted(pd.to_datetime(f["date"].unique()))
    spy_sid = portal.sids([BENCHMARK])
    if BENCHMARK not in spy_sid.index:
        raise KeyError(f"Benchmark {BENCHMARK} not found in the data")
    spy_sid = int(spy_sid[BENCHMARK])
    sids = sorted(set(f["sid"].astype(int)) | {spy_sid})
    px = portal.prices(sids, ("close",), first=dates[0].date(), adjust="total")["close"].unstack("sid").sort_index()
    px = px.ffill()                                                  # after delisting, keep the last close
    at = px.reindex(dates)                                           # close on the rating date itself
    for h in horizons:
        ahead = _dates_ahead(dates, h, grid, portal)
        later = px.reindex(ahead).set_axis(dates)
        ret = (later / at - 1).clip(upper=MONTHLY_CAP * h)
        spy_h = later[spy_sid] / at[spy_sid] - 1
        long = ret.stack(future_stack=True).rename(f"ret_{h}m").reset_index()
        long.columns = ["date", "sid", f"ret_{h}m"]
        long["sid"] = long["sid"].astype(f["sid"].dtype)
        f = f.merge(long, on=["date", "sid"], how="left")
        f[f"spy_{h}m"] = f["date"].map(spy_h)
        f[f"excess_{h}m"] = f[f"ret_{h}m"] - f[f"spy_{h}m"]
        f[f"beat_{h}m"] = (f[f"excess_{h}m"] > 0).astype(float).where(f[f"excess_{h}m"].notna())
    f = _with_period(f)
    keep = f[[f"excess_{h}m" for h in horizons]].notna().any(axis=1)
    return f[keep].reset_index(drop=True)


def _dates_ahead(dates: list[pd.Timestamp], h: int, grid: str, portal: DataPortal) -> list[pd.Timestamp]:
    """The day h months after each rating date. Monthly grid: the first trading day of the month h months later; daily
    grid: 21 x h trading days later.
    The monthly grid uses the trading days in the data: when that month has no data yet it is empty (NaT) and the answer
    is unknown. It does not use the NYSE calendar, because that only runs about a year ahead,
    and for rating dates in the last year the month h months later may fall outside its range."""
    out = []
    for d in dates:
        if grid == "M":
            m = d.year * 12 + d.month - 1 + h
            start = date(m // 12, m % 12 + 1, 1)
            days = portal.sessions(start, start.replace(day=28))
            out.append(pd.Timestamp(days[0]) if days else pd.NaT)
        else:
            out.append(pd.Timestamp(portal.session_offset(d.date(), DAYS_PER_MONTH * h)))
    return out


def _with_period(f: pd.DataFrame) -> pd.DataFrame:
    f["period"] = np.where(pd.to_datetime(f["date"]) < pd.Timestamp(SPLIT), PERIODS[0], PERIODS[1])
    return f


def _empty_answers(f: pd.DataFrame, horizons) -> pd.DataFrame:
    for h in horizons:
        for c in (f"ret_{h}m", f"spy_{h}m", f"excess_{h}m", f"beat_{h}m"):
            f[c] = pd.Series(dtype="float64")
    return f
