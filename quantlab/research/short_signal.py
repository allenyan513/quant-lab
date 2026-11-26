"""短期交易信号的研究流程：搭数据集、滚动训练、把分数变成宽表。

    data = dataset(store)                              # 每个交易日、股票池里每只一行：特征、fwd、y（读正式的因子表）
    pred = walk_forward(data.d, data.features, data.days)
    table = DY.top_bottom(to_wide(data, pred), data.universe, data.px, None, data.horizon)

目标 y：未来 horizon 个交易日的涨幅（评级日收盘到之后的收盘），在当天股票池里排第几（0–1）。
特征全部只用到评级日前一天收盘（tech.py）。答案要看未来的价格，所以用 DataPortal(store, as_of=None)；
这个模块只在研究里用。LightGBM 是研究环境的依赖，用到 walk_forward 时才导入。
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

from . import tech as T
from .panel import BENCHMARK

HORIZON = 7
FIRST = "2008-01-02"
FIRST_TEST = 2012
TRAIN_EVERY = 5                      # 训练时每 5 个交易日取一天（相邻的日子答案大量重叠）
ROUNDS = 300
TREES = dict(objective="regression", learning_rate=0.05, num_leaves=31, min_data_in_leaf=2000, feature_fraction=0.7,
             bagging_fraction=0.7, bagging_freq=1, lambda_l2=10.0, verbose=-1, num_threads=8, seed=0)
QUALITY = ("roic", "profit_stability", "gross_profitability", "sue")
MARKET = ("spy_ret_5d", "spy_ret_21d", "spy_vol_20d")     # 当天所有股票相同；模型会拿它们"认日子"死记硬背，默认不用


@dataclass
class Dataset:
    d: pd.DataFrame                  # 长表：date、sid、各个特征、fwd、y、dn（第几个交易日）
    features: list[str]              # 不含大盘特征
    market: list[str]
    universe: pd.DataFrame           # 宽表（布尔）
    px: pd.DataFrame                 # 全复权收盘价，退市后沿用最后一个价
    horizon: int

    @property
    def days(self) -> pd.DatetimeIndex:
        return self.px.index

    @property
    def sids(self) -> pd.Index:
        return self.px.columns


DEFAULT_FEATURES = ("ret_1d", "ret_3d", "ret_5d", "ret_10d", "reversal_1m", "ret_63d", "momentum_12_1", "rsi_14", "rsi_5",
                    "ma_20", "ma_50", "ma_200", "high_52w", "range_20d", "vol_20d", "vol_60d", "volume_1d", "volume_5d",
                    "down_volume_10d", "roic", "profit_stability", "gross_profitability", "sue", "earnings_yield",
                    "log_cap")                    # short_v1 用的 25 个


def dataset(store: Store, horizon: int = HORIZON, first: str = FIRST, features=DEFAULT_FEATURES) -> Dataset:
    """短期研究的数据集，**直接读正式的因子表**（features 表的每日网格）：股票池、每个因子都和线上每天打分用的是同一份数。
    新研究用它（2026-11-22 起）；加特征 = 在 quantlab/factors/ 里加一个因子、回补因子表，不用再在研究里另写一遍。

    每个交易日、当天股票池里每只一行：date、sid、各个特征（float32）、fwd（之后 horizon 个交易日的涨幅，单只截在 ±100%
    以内的不截，原样）、y（fwd 在当天股票池里的排名，0–1）、dn（第几个交易日）。答案没揭晓的日子（最后 horizon 天）不要。
    因子表里没有的日子就没有行：先用 ql features build 把每日网格回补到 first。"""
    portal = DataPortal(store, as_of=None)
    cols = list(features)
    have = set(store.sql("select * from features limit 0").columns)
    missing = [c for c in cols if c not in have]
    if missing:
        raise KeyError(f"The features table has no columns {missing}. Register them in quantlab/factors/, then backfill with ql features build")
    f = portal.table("features", ["date", "sid", "in_universe", *cols], where="grid = 'D' and date >= ?",
                     params=[pd.Timestamp(first).date()])
    if f.empty:
        raise ValueError(f"The daily grid of the features table has no rows after {first}: run ql features build --grid D --from {first} first")
    f["date"] = pd.to_datetime(f["date"])
    universe = f.pivot(index="date", columns="sid", values="in_universe").fillna(False).astype(bool)
    close = portal.price_matrix("close", first=f["date"].min().date(), adjust="total")
    days = close.index.union(universe.index)
    px = close.reindex(days).ffill()                                         # 退市以后沿用最后一个价
    universe = universe.reindex(index=days, columns=px.columns.union(universe.columns), fill_value=False)
    px = px.reindex(columns=universe.columns)
    fwd = px.shift(-horizon) / px - 1
    d = f[f["in_universe"].astype(bool)].drop(columns="in_universe").reset_index(drop=True)
    d[cols] = d[cols].astype("float32")
    pos = pd.Series(np.arange(len(days)), index=days)
    d["dn"] = d["date"].map(pos).to_numpy()
    d["fwd"] = fwd.to_numpy()[d["dn"].to_numpy(), fwd.columns.get_indexer(d["sid"])]
    d = d[np.isfinite(d["fwd"])].reset_index(drop=True)
    d["y"] = d.groupby("date")["fwd"].rank(pct=True).astype("float32")
    return Dataset(d, cols, [], universe, px, horizon)


def build_dataset(store: Store, horizon: int = HORIZON, first: str = FIRST, history_from: str = "2006-06-01") -> Dataset:
    """**原型**（5–7 号 notebook 用，留着让它们能重现）：特征在研究里用 tech.py 的宽表现算，股票池和基本面是月初的值沿用一个月。
    和线上打分不是同一份数。新研究用 dataset()。"""
    portal = DataPortal(store, as_of=None)
    start = pd.Timestamp(history_from).date()
    close = portal.price_matrix("close", first=start, adjust="total")
    split = portal.price_matrix("close", first=start, adjust="split").reindex_like(close)
    volume = portal.price_matrix("volume", first=start, adjust="split").reindex_like(close)
    days, sids = close.index, close.columns
    feats = T.technical(close, split * volume)

    m = portal.table("features", ["sid", "date", "in_universe", "market_cap", "earnings_yield", *QUALITY], where="grid = 'M'")
    universe = T.carry_forward(m[m["in_universe"]].assign(v=1.0), "v", days, sids).notna()
    universe[universe.index < pd.Timestamp(first)] = False
    for c in QUALITY:
        feats[c] = T.carry_forward(m, c, days, sids)
    prev = split.ffill().shift(1)                                           # 前一天的收盘（只调拆股）
    at_month = prev.reindex(pd.to_datetime(sorted(m["date"].unique()))).reindex(days).ffill(limit=25)
    feats["earnings_yield"] = T.carry_forward(m, "earnings_yield", days, sids) * at_month / prev    # 股价跌了，盈利收益率就高了
    feats["ey_own_pct"] = T.own_history_percentile(feats["earnings_yield"])
    cap = T.carry_forward(m, "market_cap", days, sids) * prev / at_month
    feats["log_cap"] = np.log(cap.where(cap > 0))
    features = list(feats)

    spy = close[int(portal.sids([BENCHMARK])[BENCHMARK])]
    market = {"spy_ret_5d": spy / spy.shift(5) - 1, "spy_ret_21d": spy / spy.shift(21) - 1,
              "spy_vol_20d": spy.pct_change(fill_method=None).rolling(20).std()}
    for name, s in market.items():
        feats[name] = pd.DataFrame(np.repeat(s.shift(1).to_numpy()[:, None], len(sids), 1), index=days, columns=sids)

    px = close.ffill()
    d = T.stack({**feats, "fwd": px.shift(-horizon) / px - 1}, universe, first=first)
    d = d[d["fwd"].notna()].reset_index(drop=True)
    d["y"] = d.groupby("date")["fwd"].rank(pct=True).astype("float32")
    d["dn"] = d["date"].map(pd.Series(np.arange(len(days)), index=days)).to_numpy()
    return Dataset(d, features, list(MARKET), universe, px, horizon)


def walk_forward(d: pd.DataFrame, cols: list[str], days: pd.DatetimeIndex, horizon: int = HORIZON, phase: int = 0,
                 trees: dict | None = None, rounds: int = ROUNDS, train_every: int = TRAIN_EVERY,
                 first_test: int = FIRST_TEST) -> pd.Series:
    """滚动训练：给 Y 年打分的模型，只用"答案在 Y 年第一个交易日之前已经揭晓"的评级日训练（每 train_every 天取一天，
    phase 决定取哪一批）。返回和 d 的行对齐的分数；first_test 年以前为空。"""
    import lightgbm as lgb

    pred = pd.Series(np.nan, index=d.index)
    for year in range(first_test, int(d["date"].dt.year.max()) + 1):
        first_day = int(np.searchsorted(days, np.datetime64(f"{year}-01-01")))
        train = (d["dn"] < first_day - horizon) & (d["dn"] % train_every == phase)
        test = d["date"].dt.year == year
        if not train.any() or not test.any():
            continue
        model = lgb.train(trees or TREES, lgb.Dataset(d.loc[train, cols], d.loc[train, "y"]), rounds)
        pred[test] = model.predict(d.loc[test, cols])
    return pred


def to_wide(data: Dataset, score: pd.Series) -> pd.DataFrame:
    """和 data.d 的行对齐的一列分数 → 宽表（行 = 交易日，列 = sid）。没有分数的格子为空。"""
    score = score.reindex(data.d.index)
    ok = score.notna()
    long = pd.DataFrame({"date": data.d.loc[ok, "date"], "sid": data.d.loc[ok, "sid"], "s": score[ok]})
    return long.pivot(index="date", columns="sid", values="s").reindex(index=data.days, columns=data.sids)
