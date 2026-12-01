"""Price features. Use fully adjusted close prices (adjusted for splits and dividends), so what is computed is total
return.

The old definition (legends/qc-lab/quantconnect/datasets/features.py) was computed at month end; here it is computed per
trading day, so the daily grid can use it too.
A month is 21 trading days and a year is 252. Where the window is not long enough (data just started, newly listed), the
value is empty.
"""
import numpy as np
import pandas as pd

from .registry import feature

MONTH, YEAR = 21, 252
MIN_VOL_DAYS = 120


def _need(x, rows: int) -> pd.DataFrame | None:
    c = x.close
    return c if c is not None and len(c) >= rows else None


@feature("momentum_12_1", bars=YEAR + 1, source="Jegadeesh & Titman 1993", note="old: month-end m−13 to month-end m−2")
def momentum_12_1(x):
    """Return over the past 12 months, skipping the latest month: 252 trading days ago to 21 trading days ago."""
    c = _need(x, YEAR + 1)
    if c is None:
        return pd.Series(np.nan, index=x.base.index)
    return (c.iloc[-(MONTH + 1)] / c.iloc[-(YEAR + 1)] - 1).reindex(x.base.index)


@feature("reversal_1m", bars=MONTH + 1, source="Jegadeesh 1990")
def reversal_1m(x):
    """Return over the latest month (21 trading days), negated: bigger losers score higher."""
    c = _need(x, MONTH + 1)
    if c is None:
        return pd.Series(np.nan, index=x.base.index)
    return -(c.iloc[-1] / c.iloc[-(MONTH + 1)] - 1).reindex(x.base.index)


@feature("low_volatility", bars=YEAR + 1, source="Ang et al. 2006", note="old: 12-month volatility as of last month-end")
def low_volatility(x):
    """Annualized volatility of daily returns over the latest 252 trading days, negated: steadier scores higher. Needs at least 120 daily returns."""
    c = x.close
    if c is None or len(c) < 2:
        return pd.Series(np.nan, index=x.base.index)
    r = c.pct_change(fill_method=None).iloc[-YEAR:]
    enough = r.notna().sum() >= MIN_VOL_DAYS
    return -(r.std(ddof=1) * np.sqrt(YEAR)).where(enough).reindex(x.base.index)
