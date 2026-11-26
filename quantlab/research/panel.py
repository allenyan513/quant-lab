"""面板和答案。

面板 = 每个评级日、股票池里每只证券一行：features 表的列（因子、股票池的列），加上"答案"：
    ret_<h>m      评级日收盘到 h 个月后那天收盘的总收益（全复权），最多算 +1,000% × h
    spy_<h>m      同一段时间 SPY 的总收益
    excess_<h>m   ret − spy
    beat_<h>m     跑赢 SPY 为 1，没跑赢为 0，没有答案为空
    period        "2008-2020" 或 "2021+"

这是平台里唯一允许看未来的地方之一：答案要用评级日之后的价格，所以用 DataPortal(store, as_of=None)。

和旧尺子（legends/qc-lab/quantconnect/00_research/grading.py 的 load_panel）的对应：
- 旧的从 QC 数据仓库的几张月度表拼，新的直接读 features 表和日线。
- 旧代码的 month（整数月）在这里就是 date（评级日）；"下个月"换成"下一个评级日"。
- "h 个月后"：月度网格是 h 个月之后那个月的第一个交易日；每天的网格是 21 × h 个交易日之后。
- 收益从评级日当天的收盘算起。这和旧尺子一致（旧的用"每月第一个交易日的收盘"）。
- 退市：价格停在最后一个收盘价（ffill），不额外记 −100%。
"""
from collections.abc import Sequence
from datetime import date

import numpy as np
import pandas as pd

from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

STUDY_START = date(2008, 1, 1)
SPLIT = date(2021, 1, 1)             # 两段：2008–2020、2021 至今
MONTHLY_CAP = 10.0                   # 一个月的收益最多算 +1,000%
BENCHMARK = "SPY"
DAYS_PER_MONTH = 21
PERIODS = ("2008-2020", "2021+")


def answer_cols(horizon: int = 12) -> tuple[str, str]:
    """(beat, excess) 两列的名字：默认是 beat_12m、excess_12m。"""
    return f"beat_{horizon}m", f"excess_{horizon}m"


def model_scores(d: pd.DataFrame, version: str) -> pd.Series:
    """把模型的 score 套到面板上：每个评级日把那天的行（行索引换成 sid）交给 models.get(version).score，
    结果按 d 的行对齐。面板只有股票池里的行，和每日评级时模型拿到的一样。"""
    from quantlab import models

    m = models.get(version)
    parts = [m.score(g.set_index("sid"))[0].set_axis(g.index) for _, g in d.groupby("date", sort=False)]
    return (pd.concat(parts) if parts else pd.Series(dtype="float64")).reindex(d.index).astype("float64")


def load_panel(store: Store, horizons: Sequence[int] = (12,), grid: str = "M", first: date = STUDY_START,
               columns: Sequence[str] | None = None, last: date | None = None) -> pd.DataFrame:
    """股票池里每个评级日、每只证券一行：features 的列、各个 horizon 的答案、period。
    columns 只限制读 features 的哪些列（sid、date、symbol、adv_60d 总会带上）。
    只留至少有一个 horizon 有答案的行；某个 horizon 还没到期的，它那几列为空。"""
    horizons = sorted(set(int(h) for h in horizons))
    if not horizons:
        raise ValueError("Give at least one horizon")
    portal = DataPortal(store, as_of=None)                          # 全部可见：答案要看未来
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
    px = px.ffill()                                                  # 退市后沿用最后一个收盘价
    at = px.reindex(dates)                                           # 评级日当天的收盘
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
    """每个评级日 h 个月后的那一天。月度网格：h 个月后那个月的第一个交易日；每天的网格：21 × h 个交易日后。
    月度网格用数据里的交易日：那个月还没有数据时为空（NaT），答案未知。不用纽交所日历，因为它只往后排一年左右，
    最近一年的评级日 h 个月后的那个月可能超出它的范围。"""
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
