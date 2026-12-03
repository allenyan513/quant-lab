"""Features for the short-term signal: technical indicators, volume, and the position of valuation relative to its own
history (for short-horizon research, wide tables).

    feats = technical(close, dollar_volume)          # {name: wide table}, rows = trading days, columns = sid

**Point-in-time**: row D of every table only uses data up to the D-1 close (shift(1) applied at the end). The price of
rating date D itself never enters the features.
There is a test in test_tech.py for exactly this: change every price after a given day and the features of that day and
earlier do not change at all.

These are research prototypes. Whichever turns out useful and should go into the ratings is added to quantlab/features/
following the feature rules.
"""
import numpy as np
import pandas as pd

RETURN_WINDOWS = (1, 3, 5, 10, 21, 63)
MA_WINDOWS = (20, 50, 200)
YEAR = 252


def rsi(close: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    """Wilder's RSI (0-100): over the last n days, the share of the size of up moves in "up + down" (exponential
    smoothing). Low = oversold. No shift."""
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    down = (-d.clip(upper=0)).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    return 100 * up / (up + down)


def technical(close: pd.DataFrame, dollar_volume: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """close: fully adjusted close (days without a price are empty, do not ffill first); dollar_volume: turnover of the
    day. Same rows and columns.
    Every returned table has already had shift(1)."""
    ret = close.pct_change(fill_method=None)
    f = {f"ret_{n}d": close / close.shift(n) - 1 for n in RETURN_WINDOWS}
    f["mom_12_1"] = close.shift(21) / close.shift(YEAR) - 1
    f["rsi_14"], f["rsi_5"] = rsi(close, 14), rsi(close, 5)
    for n in MA_WINDOWS:
        f[f"ma_{n}"] = close / close.rolling(n, min_periods=n).mean() - 1            # how far from the n-day moving average
    f["high_52w"] = close / close.rolling(YEAR, min_periods=120).max() - 1          # how far from the one-year high (<= 0)
    low, high = close.rolling(20, min_periods=15).min(), close.rolling(20, min_periods=15).max()
    f["range_20d"] = (close - low) / (high - low).where(high > low)                  # position between the 20-day high and low (0-1)
    f["vol_20d"] = ret.rolling(20, min_periods=15).std()
    f["vol_60d"] = ret.rolling(60, min_periods=40).std()
    usual = dollar_volume.rolling(60, min_periods=40).median()
    f["volume_1d"] = dollar_volume / usual.where(usual > 0)                          # yesterday's turnover as a multiple of the usual
    f["volume_5d"] = dollar_volume.rolling(5, min_periods=3).mean() / usual.where(usual > 0)
    down_days = dollar_volume.where(ret < 0, 0.0).rolling(10, min_periods=7).sum()
    f["down_volume_10d"] = down_days / dollar_volume.rolling(10, min_periods=7).sum().where(lambda t: t > 0)  # share of turnover on down days over 10 days
    return {k: v.shift(1) for k, v in f.items()}


def own_history_percentile(x: pd.DataFrame, window: int = 3 * YEAR, min_periods: int = YEAR) -> pd.DataFrame:
    """For each security: where today's value ranks within its own past `window` days (0-1, 1 = highest). No shift; the
    caller guarantees x is already point-in-time correct."""
    return x.rolling(window, min_periods=min_periods).rank(pct=True)


def carry_forward(monthly: pd.DataFrame, value: str, days: pd.DatetimeIndex, columns, limit: int = 25) -> pd.DataFrame:
    """Monthly features table (with columns date, sid and value) -> daily wide table: each trading day uses the value of
    the latest monthly rating date, carried forward at most `limit` days.
    The feature of monthly rating date D only uses data up to D-1, so it is usable from day D itself."""
    wide = monthly.pivot(index="date", columns="sid", values=value)
    return wide.reindex(days).ffill(limit=limit).reindex(columns=columns)


def stack(features: dict[str, pd.DataFrame], universe: pd.DataFrame, every: int = 1, first=None) -> pd.DataFrame:
    """Wide table -> long table (one row per security in the pool on each rating date, columns = date, sid and the
    features). every=5: take one day out of every 5 trading days."""
    days = universe.index[universe.index >= pd.Timestamp(first)] if first is not None else universe.index
    days = days[::every]
    mask = universe.reindex(days).to_numpy(bool)
    r, c = np.nonzero(mask)
    out = {"date": days.to_numpy()[r], "sid": universe.columns.to_numpy()[c]}
    for name, wide in features.items():
        out[name] = wide.reindex(index=days, columns=universe.columns).to_numpy(np.float32)[r, c]
    return pd.DataFrame(out)
