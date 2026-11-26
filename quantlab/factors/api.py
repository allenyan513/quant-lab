"""股票池和因子表。

    build_features(portal, dates, grid, names)  算出这些评级日的因子表（列符合 features 表的结构）
    write_features(store, df, note)             并入 features 表（按主键合并）并提交
    factor_names()                              全部登记的因子
    month_starts(portal, first, last)           每月第一个交易日（月度网格）

每个评级日 D 内部用 portal.at(D)（D 的 00:00），所以只用到 D−1 收盘为止的数据；传进来的 portal 的 as_of
不影响结果。

注意：names 只算一部分因子时，结果不能直接 write_features——append 按主键整行覆盖，会把没算的因子列冲成空。
ql features build --only 会先读出已有的行、把新列并上去再写（见 merge_existing）。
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

from . import fundamental, price, technical  # noqa: F401  导入即登记因子
from .registry import FACTORS, Inputs
from .universe import NAME as UNIVERSE_NAME
from .universe import universe

FX_MAX_AGE_DAYS = 10                  # 汇率最多往前找 10 天（和市值一样）
NOT_MONEY = {"shares_diluted"}        # 财报里不是金额的科目，不换算

__all__ = ["UNIVERSE_NAME", "build_features", "write_features", "factor_names", "month_starts", "inputs",
           "merge_existing", "with_month_rows"]


def factor_names() -> list[str]:
    """全部登记的因子，按登记的先后。"""
    return list(FACTORS)


def inputs(portal: DataPortal, on: date, names: Sequence[str] | None = None) -> Inputs:
    """评级日 on 的输入：股票池，加上 names 这些因子需要的财报和日线。build_features 和测试共用。"""
    names = _check_names(names)
    p = portal.at(on)
    base = universe(p, on)
    need_q = max((FACTORS[n].quarters for n in names), default=0)
    need_bars = max((FACTORS[n].bars for n in names), default=0)
    q = _to_usd(p, _with_currency(p, p.statements(base.index, "Q", last=need_q))) if need_q else None
    close = None
    if need_bars:
        first = p.session_offset(p.visible_through, -(need_bars - 1)) if need_bars > 1 else p.visible_through
        # 只留交易日的行：价格因子按"倒数第 N 根"取数，数据里混进休市日的行（比如加密货币的报价）会把位置错开
        days = pd.DatetimeIndex(pd.to_datetime(p.sessions(first, p.visible_through)))
        close = p.price_matrix("close", first=first, adjust="total").reindex(index=days, columns=base.index)
    return Inputs(on, base, q, close, _dollar_volume(p, base, max((FACTORS[n].volume_bars for n in names), default=0)))


def _dollar_volume(p: DataPortal, base: pd.DataFrame, bars: int) -> pd.DataFrame | None:
    """最近 bars 个交易日每天的成交额：只调拆股的收盘价 × 成交量（两边的调整互相抵消，等于当天真实的成交额）。
    没有日线的日子为空；有日线但没成交是 0。"""
    if not bars:
        return None
    first = p.session_offset(p.visible_through, -(bars - 1)) if bars > 1 else p.visible_through
    days = pd.DatetimeIndex(pd.to_datetime(p.sessions(first, p.visible_through)))
    px = p.prices(None, ("close", "volume"), first, adjust="split")
    return (px["close"] * px["volume"]).unstack("sid").reindex(index=days, columns=base.index)


def build_features(portal: DataPortal, dates: Sequence[date], grid: Literal["M", "D"] = "D",
                   names: Sequence[str] | None = None) -> pd.DataFrame:
    """算出这些评级日的因子表，列符合 features 表的结构。names=None 算全部登记的因子。
    dates 必须是交易日，而且不能晚于数据最后一天的下一个交易日。"""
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
            v = pd.Series(FACTORS[n].func(x), dtype="float64").reindex(row.index)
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
    """grid D 的行里，每月第一个交易日的那些再复制一份标成 grid M，拼在后面。
    月度网格不再单独算（2026-11-22）：同一天算出来的东西完全一样，grid 只是标签。每日流水线和 ql features build
    写每日网格时都调它，月度网格就跟着每日网格走，不会断。"""
    d = df[df["grid"] == "D"]
    if d.empty:
        return df
    days = pd.to_datetime(d["date"])
    starts = {pd.Timestamp(x) for x in month_starts(portal, days.min().date(), days.max().date())}
    month = d[days.isin(starts)].assign(grid="M")
    return pd.concat([df, month], ignore_index=True) if len(month) else df


def write_features(store: Store, df: pd.DataFrame, note: str = "") -> str:
    """把因子表并入 features（按主键 sid、date、grid 合并，新行覆盖旧行），提交，返回新版本名。"""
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
    """只算了部分因子的结果，并上表里已有的其他因子列，得到可以直接写表的整行。
    已有的行按 (sid, date, grid) 对上；对不上的（新进候选的证券）其他因子为空。"""
    full = portal.at(None)
    keep = []
    for (on, grid), part in df.groupby(["date", "grid"], sort=True):
        old = full.features(on=pd.Timestamp(on).date(), grid=grid, only_universe=False)
        others = [c for c in old.columns if c not in FEATURE_BASE and c not in part.columns]
        keep.append(part.join(old[others], on="sid") if others else part)
    return pd.concat(keep, ignore_index=True) if keep else df


def month_starts(portal: DataPortal, first: date, last: date) -> list[date]:
    """first 到 last（两头都含）之间每月的第一个交易日。first 落在月中时，那个月不算（它的第一个交易日在 first 之前）。
    数据范围内用数据里的交易日，之后（未来）用纽交所的日历。"""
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
    """给财报的每一期加上报表的币种（currency）。DataPortal.statements 的返回里没有这一列，
    所以按同样的时点规则另外读一次：每个报告期取可见的最新版本的币种。"""
    if q.empty:
        return q.assign(currency=pd.Series(dtype="object"))
    cur = p.table("statements", ["sid", "period_end", "version", "currency"],
                  where="freq = 'Q' and sid in (select unnest(?::integer[]))", params=[[int(s) for s in q["sid"].unique()]])
    cur = cur.sort_values("version").drop_duplicates(["sid", "period_end"], keep="last")[["sid", "period_end", "currency"]]
    return q.merge(cur, on=["sid", "period_end"], how="left")


def _to_usd(p: DataPortal, q: pd.DataFrame) -> pd.DataFrame:
    """把财报的金额科目换成美元：一律按 D−1 当天或之前最近的汇率（最多往前找 10 天），美元是 1。
    同一家公司所有季度乘的是同一个数，所以单一币种公司的比率类因子不变；换过币种的公司换算后才能放在一起算。
    找不到汇率：金额变成空值，基本面因子为空。加一列 usd_rate（用了哪个汇率）。"""
    rates = fx_rates(p)
    rate = q["currency"].map(rates).astype("float64")
    rate[q["currency"] == "USD"] = 1.0
    money = [c for c in STATEMENT_ITEMS if c in q.columns and c not in NOT_MONEY]
    q = q.copy()
    q[money] = q[money].mul(rate, axis=0)
    q["usd_rate"] = rate
    return q


def fx_rates(p: DataPortal) -> pd.Series:
    """每种货币在 p.visible_through 当天或之前最近的汇率（1 单位值多少美元），超过 10 天的不算。不含美元。"""
    vt = p.visible_through
    fx = p.table("fx_daily", ["currency", "date", "usd_per_unit"], where="date >= ? and date <= ?",
                 params=[vt - timedelta(days=FX_MAX_AGE_DAYS), vt])
    if fx.empty:
        return pd.Series(dtype="float64")
    return fx.sort_values("date").groupby("currency")["usd_per_unit"].last()


def _check_names(names: Sequence[str] | None) -> list[str]:
    names = list(FACTORS) if names is None else list(dict.fromkeys(names))
    unknown = [n for n in names if n not in FACTORS]
    if unknown:
        raise KeyError(f"These factors are not registered: {unknown}; registered: {list(FACTORS)}")
    return names
