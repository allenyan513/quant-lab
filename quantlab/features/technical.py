"""Technical features: recent returns, RSI, moving averages, position vs highs and lows, volatility, volume. Any strategy
reads them from the features table like every other feature.

They were first added for the 7-day signal (issue #145 item one). Source is the research prototype
research/02_grades_short/tech.py (notebooks research/02_grades_short/5, 6). The prototype computes everything at once on wide tables of the full history,
here each rating date takes only the latest 253 daily bars to compute the last day's value; the two sides share no
computation, and test_technical.py checks them against each other one by one.

Two ways these differ from other features:
- **Not "larger is better"**: these are raw material for the machine learning model, which learns the direction itself.
  Do not rank by them alone.
- ret_21d and mom_12_1 of the prototype were not moved over: the existing reversal_1m (= -ret_21d) and momentum_12_1 are
  exactly those.

Point-in-time: the last row of Inputs.close and Inputs.dollar_volume is the trading day before the rating date (D-1);
the price of the rating date itself does not come in.
"""
import numpy as np
import pandas as pd

from .registry import feature

YEAR = 252
BARS = YEAR + 1                    # always take 253 bars: RSI is exponentially smoothed, the longer the window the closer to the value computed on the full history


def _nan(x) -> pd.Series:
    return pd.Series(np.nan, index=x.base.index)


def _out(x, values, columns) -> pd.Series:
    return pd.Series(values, index=columns, dtype="float64").reindex(x.base.index)


def _count(a: np.ndarray) -> np.ndarray:
    return np.isfinite(a).sum(axis=0)


def _daily_returns(c: np.ndarray) -> np.ndarray:
    """Daily returns (one row fewer than the input). If either of two adjacent days has no price: empty."""
    with np.errstate(invalid="ignore", divide="ignore"):
        return c[1:] / c[:-1] - 1


def _ret(n: int):
    def func(x):
        c = x.close
        if c is None or len(c) < n + 1:
            return _nan(x)
        return (c.iloc[-1] / c.iloc[-(n + 1)] - 1).reindex(x.base.index)
    func.__doc__ = f"Return over the latest {n} trading days (to the D−1 close)."
    return func


for _n in (1, 3, 5, 10, 63):
    feature(f"ret_{_n}d", bars=_n + 1, source="research/02_grades_short/tech.py")(_ret(_n))


def _rsi(n: int):
    def func(x):
        c = x.close
        if c is None or len(c) < n + 1:
            return _nan(x)
        a = c.to_numpy("float64")
        d = a[1:] - a[:-1]
        up, down = _wilder(np.clip(d, 0, None), n), _wilder(np.clip(-d, 0, None), n)
        with np.errstate(invalid="ignore", divide="ignore"):
            return _out(x, 100 * up / (up + down), c.columns)
    func.__doc__ = f"Wilder's RSI (0–100), {n} days: gains as a share of gains plus losses. Low = oversold."
    return func


def _wilder(v: np.ndarray, n: int) -> np.ndarray:
    """The value Wilder smoothing (exponential average with weight 1/n) reaches at the last row. At least n values are
    needed, otherwise empty.
    With k missing days in between: the old average decays k more times, then is merged with the new value by weight
    (consistent with pandas ewm(adjust=False))."""
    alpha = 1.0 / n
    avg = np.full(v.shape[1], np.nan)
    seen = np.zeros(v.shape[1], dtype=int)
    gap = np.zeros(v.shape[1], dtype=int)              # days empty since the last valid value
    for row in v:
        ok = np.isfinite(row)
        first = ok & (seen == 0)
        later = ok & (seen > 0)
        old = (1 - alpha) ** (gap + 1)
        with np.errstate(invalid="ignore"):
            avg = np.where(later, (old * avg + alpha * row) / (old + alpha), np.where(first, row, avg))
        seen += ok
        gap = np.where(ok, 0, gap + (seen > 0))
    return np.where(seen >= n, avg, np.nan)


for _n in (14, 5):
    feature(f"rsi_{_n}", bars=BARS, source="Wilder 1978; research/02_grades_short/tech.py")(_rsi(_n))


def _ma(n: int):
    def func(x):
        c = x.close
        if c is None or len(c) < n:
            return _nan(x)
        a = c.to_numpy("float64")
        return _out(x, a[-1] / a[-n:].mean(axis=0) - 1, c.columns)        # one missing day among the n days: empty
    func.__doc__ = f"How far the D−1 close is from its {n}-day moving average (ratio). All {n} days must have a price."
    return func


for _n in (20, 50, 200):
    feature(f"ma_{_n}", bars=_n, source="research/02_grades_short/tech.py")(_ma(_n))


@feature("high_52w", bars=YEAR, source="George & Hwang 2004; research/02_grades_short/tech.py")
def high_52w(x):
    """How far the D−1 close is from the highest close of the latest 252 trading days (≤ 0). Needs prices on at least 120 days."""
    c = x.close
    if c is None or len(c) < 1:
        return _nan(x)
    a = c.to_numpy("float64")[-YEAR:]
    top = np.where(_count(a) >= 120, np.nanmax(np.where(np.isfinite(a), a, -np.inf), axis=0), np.nan)
    return _out(x, a[-1] / top - 1, c.columns)


@feature("range_20d", bars=20, source="research/02_grades_short/tech.py")
def range_20d(x):
    """Where the D−1 close sits between the lowest and highest close of the latest 20 trading days (0 = lowest, 1 = highest). Needs prices on at least 15 days; empty when high equals low."""
    c = x.close
    if c is None or len(c) < 1:
        return _nan(x)
    a = c.to_numpy("float64")[-20:]
    ok = _count(a) >= 15
    low = np.where(ok, np.nanmin(np.where(np.isfinite(a), a, np.inf), axis=0), np.nan)
    high = np.where(ok, np.nanmax(np.where(np.isfinite(a), a, -np.inf), axis=0), np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        return _out(x, np.where(high > low, (a[-1] - low) / (high - low), np.nan), c.columns)


def _vol(n: int, least: int):
    def func(x):
        c = x.close
        if c is None or len(c) < 2:
            return _nan(x)
        r = _daily_returns(c.to_numpy("float64"))[-n:]
        return _out(x, _std(r, least), c.columns)
    func.__doc__ = f"Std of the latest {n} daily returns (not annualized). Needs at least {least}."
    return func


def _std(r: np.ndarray, least: int) -> np.ndarray:
    k = _count(r)
    mean = np.where(k > 0, np.nansum(r, axis=0) / np.maximum(k, 1), np.nan)
    ss = np.nansum((r - mean) ** 2, axis=0)
    return np.where(k >= max(least, 2), np.sqrt(ss / np.maximum(k - 1, 1)), np.nan)


feature("vol_20d", bars=21, source="research/02_grades_short/tech.py")(_vol(20, 15))
feature("vol_60d", bars=61, source="research/02_grades_short/tech.py")(_vol(60, 40))


def _usual(dv: np.ndarray) -> np.ndarray:
    """The usual turnover: the median of the last 60 days (at least 40 days with data). Values not greater than 0 count
    as unknown."""
    a = dv[-60:]
    k = _count(a)
    med = np.full(a.shape[1], np.nan)
    cols = k >= 40
    if cols.any():
        med[cols] = np.nanmedian(a[:, cols], axis=0)
    return np.where(med > 0, med, np.nan)


@feature("volume_1d", volume_bars=60, source="research/02_grades_short/tech.py")
def volume_1d(x):
    """D−1 dollar volume as a multiple of usual (60-day median)."""
    v = x.dollar_volume
    if v is None or len(v) < 1:
        return _nan(x)
    a = v.to_numpy("float64")
    return _out(x, a[-1] / _usual(a), v.columns)


@feature("volume_5d", volume_bars=60, source="research/02_grades_short/tech.py")
def volume_5d(x):
    """Average dollar volume over the latest 5 days as a multiple of usual (60-day median). Needs data on at least 3 of the 5 days."""
    v = x.dollar_volume
    if v is None or len(v) < 1:
        return _nan(x)
    a = v.to_numpy("float64")
    five = a[-5:]
    k = _count(five)
    mean = np.where(k >= 3, np.nansum(five, axis=0) / np.maximum(k, 1), np.nan)
    return _out(x, mean / _usual(a), v.columns)


@feature("down_volume_10d", bars=11, volume_bars=10, source="research/02_grades_short/tech.py")
def down_volume_10d(x):
    """Share of the latest 10 days' dollar volume traded on down days (0–1). High = selling on heavy volume. Needs data on at least 7 of the 10 days."""
    c, v = x.close, x.dollar_volume
    if c is None or v is None or len(c) < 2 or len(v) < 1:
        return _nan(x)
    cols = c.columns.intersection(v.columns)
    dv = v[cols].to_numpy("float64")[-10:]
    r = _daily_returns(c[cols].to_numpy("float64"))[-len(dv):]
    if len(r) < len(dv):                                      # fewer daily bars than turnover rows (data just started): pad with empty in front, counted as "not a down day"
        r = np.vstack([np.full((len(dv) - len(r), len(cols)), np.nan), r])
    with np.errstate(invalid="ignore"):
        down = np.where(r < 0, dv, 0.0)
    total = np.where(_count(dv) >= 7, np.nansum(dv, axis=0), np.nan)
    part = np.where(_count(down) >= 7, np.nansum(down, axis=0), np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        return _out(x, np.where(total > 0, part / total, np.nan), cols)


@feature("log_cap", source="research/02_grades_short/short_signal.py", note="The prototype rolled the monthly market cap forward by price; this uses the D−1 market cap directly")
def log_cap(x):
    """Natural log of market cap (D−1)."""
    cap = x.base["market_cap"].astype("float64")
    return np.log(cap.where(cap > 0))
