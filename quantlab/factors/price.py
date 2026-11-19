"""价格因子（M2 文档 4.3 节）。用全复权的收盘价（拆股和分红都调过），所以算出来的是总收益。

旧定义（legends/qc-lab/quantconnect/datasets/features.py）按月末算，这里按交易日算，这样每天的网格也能用。
一个月按 21 个交易日，一年按 252 个。窗口不够长（数据开始不久、新上市）的为空。
"""
import numpy as np
import pandas as pd

from .registry import factor

MONTH, YEAR = 21, 252
MIN_VOL_DAYS = 120


def _need(x, rows: int) -> pd.DataFrame | None:
    c = x.close
    return c if c is not None and len(c) >= rows else None


@factor("momentum_12_1", bars=YEAR + 1, source="Jegadeesh & Titman 1993", note="旧：m−13 月末到 m−2 月末")
def momentum_12_1(x):
    """过去 12 个月的收益，去掉最近 1 个月：252 个交易日前到 21 个交易日前。"""
    c = _need(x, YEAR + 1)
    if c is None:
        return pd.Series(np.nan, index=x.base.index)
    return (c.iloc[-(MONTH + 1)] / c.iloc[-(YEAR + 1)] - 1).reindex(x.base.index)


@factor("reversal_1m", bars=MONTH + 1, source="Jegadeesh 1990")
def reversal_1m(x):
    """最近 1 个月（21 个交易日）的收益，取负号：跌得多的分高。"""
    c = _need(x, MONTH + 1)
    if c is None:
        return pd.Series(np.nan, index=x.base.index)
    return -(c.iloc[-1] / c.iloc[-(MONTH + 1)] - 1).reindex(x.base.index)


@factor("low_volatility", bars=YEAR + 1, source="Ang et al. 2006", note="旧：上个月末的 12 个月波动率")
def low_volatility(x):
    """最近 252 个交易日日收益的年化波动率，取负号：越稳分越高。至少要 120 个日收益。"""
    c = x.close
    if c is None or len(c) < 2:
        return pd.Series(np.nan, index=x.base.index)
    r = c.pct_change(fill_method=None).iloc[-YEAR:]
    enough = r.notna().sum() >= MIN_VOL_DAYS
    return -(r.std(ddof=1) * np.sqrt(YEAR)).where(enough).reindex(x.base.index)
