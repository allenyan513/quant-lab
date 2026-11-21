"""事件研究：一件事（财报公告、评级变动……）发生以后，股价相对 SPY 怎么走。

    paths = event_paths(store, events, before=1, after=70)     # 每个事件一行，列是相对事件日的第几个交易日
    drift = excess(paths, start=3, end=66)                     # 第 3 天收盘买、第 66 天收盘卖，相对 SPY 的超额收益
    group = prior_quantile_groups(events["date"], signal)     # 按"上一个季度"的分界线分 5 组
    table = by_quarter(drift, group, events["date"])           # 每个季度、每组的平均

第 0 天 = 事件日（不是交易日就顺延到下一个交易日）。答案要看事件之后的价格，所以用
DataPortal(store, as_of=None)；这个模块和 panel.py 一样，是平台里允许看未来的地方。
价格是全复权的总收益；退市以后沿用最后一个收盘价（和 panel.py 相同）。
"""
import numpy as np
import pandas as pd

from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

from .panel import BENCHMARK

GROUPS = 5


def event_paths(store: Store, events: pd.DataFrame, before: int = 1, after: int = 63) -> dict[str, pd.DataFrame]:
    """events：有 sid、date 两列。返回 {"stock": 表, "spy": 表}，行和 events 对齐，列是 −before … after。
    格子里是"第 k 天的收盘 ÷ 第 −before 天的收盘"。价格缺（还没上市、数据还没到那天）就是空。"""
    portal = DataPortal(store, as_of=None)
    spy = int(portal.sids([BENCHMARK])[BENCHMARK])
    dates = pd.to_datetime(events["date"])
    px = portal.prices(sorted(set(events["sid"].astype(int)) | {spy}), ("close",),
                       first=portal.session_offset(dates.min().date(), -(before + 5)), adjust="total")
    px = px["close"].unstack("sid").sort_index().ffill()
    values = px.to_numpy()
    row = px.index.searchsorted(dates.to_numpy())                    # 事件日（或之后第一个交易日）在第几行
    col = px.columns.get_indexer(events["sid"].astype(int))
    ks = np.arange(-before, after + 1)
    at = row[:, None] + ks[None, :]
    ok = (at >= 0) & (at < len(px)) & (col[:, None] >= 0)
    at = at.clip(0, len(px) - 1)
    stock = np.where(ok, values[at, col[:, None].clip(0)], np.nan)
    bench = np.where(ok, values[at, px.columns.get_loc(spy)], np.nan)
    return {"stock": pd.DataFrame(stock / stock[:, [0]], index=events.index, columns=ks),
            "spy": pd.DataFrame(bench / bench[:, [0]], index=events.index, columns=ks)}


def excess(paths: dict[str, pd.DataFrame], start: int, end: int | None = None, cap: float = 30.0):
    """从第 start 天收盘到第 end 天收盘，股票的收益 − SPY 的收益。
    end 给一个数：返回一列；end=None：返回从 start 起每一天的累计值（画曲线用）。
    股票的收益最多算 +cap（3,000%，和尺子对 3 个月的上限一样）。"""
    s, b = paths["stock"], paths["spy"]
    if end is not None:
        return (s[end] / s[start] - 1).clip(upper=cap) - (b[end] / b[start] - 1)
    later = [k for k in s.columns if k >= start]
    return (s[later].div(s[start], axis=0) - 1).clip(upper=cap) - (b[later].div(b[start], axis=0) - 1)


def prior_quantile_groups(dates: pd.Series, signal: pd.Series, groups: int = GROUPS, min_events: int = 100) -> pd.Series:
    """把事件按信号分成 groups 组（1 = 最低，groups = 最高）。分界线取**上一个日历季度**全部事件的分位数：
    事件发生时，同一个季度里别的公司还没公告，不能拿来比。上一个季度不到 min_events 个事件：不分组（空）。"""
    quarter = pd.PeriodIndex(pd.to_datetime(dates), freq="Q")
    out = pd.Series(np.nan, index=signal.index)
    qs = np.arange(1, groups) / groups
    for q in quarter.unique():
        prev = signal[quarter == q - 1].dropna()
        now = signal[quarter == q].dropna()
        if len(prev) < min_events or now.empty:
            continue
        out.loc[now.index] = np.searchsorted(prev.quantile(qs).to_numpy(), now.to_numpy(), side="left") + 1
    return out


def by_quarter(value: pd.Series, group: pd.Series, dates: pd.Series, beat: bool = False) -> pd.DataFrame:
    """每个日历季度（行）、每组（列）的平均。beat=True：算"超额收益 > 0 的比例"。
    事件扎堆在财报季，先在季度里平均、再对季度平均，每个季度一票，t 也在季度这串数上算。"""
    d = pd.DataFrame({"v": value, "g": group, "q": pd.PeriodIndex(pd.to_datetime(dates), freq="Q")}).dropna()
    if beat:
        d["v"] = (d["v"] > 0).astype(float)
    return d.groupby(["q", "g"])["v"].mean().unstack("g")
