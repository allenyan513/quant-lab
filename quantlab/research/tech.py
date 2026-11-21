"""短期信号用的特征：技术指标、成交量、估值相对自己历史的位置（短周期研究用，宽表）。

    feats = technical(close, dollar_volume)          # {名字: 宽表}，行 = 交易日，列 = sid

**时点**：每张表的第 D 行只用到 D−1 收盘为止的数据（算完统一 shift(1)）。评级日 D 当天的价格不会进特征。
test_m2_tech.py 里有一条测试专门查这件事：把某一天以后的价格全改掉，那天及以前的特征一个数都不变。

这些是研究用的原型。哪个有用、要进评级，再按因子的规矩加进 quantlab/factors/（契约 K6）。
"""
import numpy as np
import pandas as pd

RETURN_WINDOWS = (1, 3, 5, 10, 21, 63)
MA_WINDOWS = (20, 50, 200)
YEAR = 252


def rsi(close: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    """Wilder 的 RSI（0–100）：最近 n 天里，涨的幅度占"涨 + 跌"的比例（指数平滑）。低 = 超卖。没有 shift。"""
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    down = (-d.clip(upper=0)).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    return 100 * up / (up + down)


def technical(close: pd.DataFrame, dollar_volume: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """close：全复权收盘价（没有价格的日子为空，不要先 ffill）；dollar_volume：当天成交额。行列相同。
    返回的每张表都已经 shift(1)。"""
    ret = close.pct_change(fill_method=None)
    f = {f"ret_{n}d": close / close.shift(n) - 1 for n in RETURN_WINDOWS}
    f["mom_12_1"] = close.shift(21) / close.shift(YEAR) - 1
    f["rsi_14"], f["rsi_5"] = rsi(close, 14), rsi(close, 5)
    for n in MA_WINDOWS:
        f[f"ma_{n}"] = close / close.rolling(n, min_periods=n).mean() - 1            # 离 n 日均线多远
    f["high_52w"] = close / close.rolling(YEAR, min_periods=120).max() - 1          # 离一年最高价多远（≤ 0）
    low, high = close.rolling(20, min_periods=15).min(), close.rolling(20, min_periods=15).max()
    f["range_20d"] = (close - low) / (high - low).where(high > low)                  # 在 20 天高低点之间的位置（0–1）
    f["vol_20d"] = ret.rolling(20, min_periods=15).std()
    f["vol_60d"] = ret.rolling(60, min_periods=40).std()
    usual = dollar_volume.rolling(60, min_periods=40).median()
    f["volume_1d"] = dollar_volume / usual.where(usual > 0)                          # 昨天的成交额是平时的几倍
    f["volume_5d"] = dollar_volume.rolling(5, min_periods=3).mean() / usual.where(usual > 0)
    down_days = dollar_volume.where(ret < 0, 0.0).rolling(10, min_periods=7).sum()
    f["down_volume_10d"] = down_days / dollar_volume.rolling(10, min_periods=7).sum().where(lambda t: t > 0)  # 10 天里下跌日成交占比
    return {k: v.shift(1) for k, v in f.items()}


def own_history_percentile(x: pd.DataFrame, window: int = 3 * YEAR, min_periods: int = YEAR) -> pd.DataFrame:
    """每只证券：今天的值在它自己过去 window 天里排第几（0–1，1 = 最高）。没有 shift，调用方保证 x 已经是时点正确的。"""
    return x.rolling(window, min_periods=min_periods).rank(pct=True)


def carry_forward(monthly: pd.DataFrame, value: str, days: pd.DatetimeIndex, columns, limit: int = 25) -> pd.DataFrame:
    """月度因子表（有 date、sid 和 value 列）→ 每天的宽表：每个交易日用最近一个月度评级日的值，最多沿用 limit 天。
    月度评级日 D 的因子本来就只用到 D−1，所以从 D 当天起可用。"""
    wide = monthly.pivot(index="date", columns="sid", values=value)
    return wide.reindex(days).ffill(limit=limit).reindex(columns=columns)


def stack(features: dict[str, pd.DataFrame], universe: pd.DataFrame, every: int = 1, first=None) -> pd.DataFrame:
    """宽表 → 长表（每个评级日、股票池里每只证券一行，列 = date、sid 和各个特征）。every=5：每 5 个交易日取一天。"""
    days = universe.index[universe.index >= pd.Timestamp(first)] if first is not None else universe.index
    days = days[::every]
    mask = universe.reindex(days).to_numpy(bool)
    r, c = np.nonzero(mask)
    out = {"date": days.to_numpy()[r], "sid": universe.columns.to_numpy()[c]}
    for name, wide in features.items():
        out[name] = wide.reindex(index=days, columns=universe.columns).to_numpy(np.float32)[r, c]
    return pd.DataFrame(out)
