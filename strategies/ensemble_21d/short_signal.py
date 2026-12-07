"""Short-term research data and training for research.ipynb: build the dataset, rolling training, scores -> wide table.

Copied on 2026-12-07 from Allen's short-term research code, keeping only what research.ipynb uses (dataset,
walk_forward, to_wide and the model settings), so this folder runs on its own.

    data = dataset(DataPortal(store, as_of=None))      # one row per stock in the pool on each trading day: features, fwd, y
    pred = walk_forward(data.d, data.features, data.days)
    table = DY.top_bottom(to_wide(data, pred), data.universe, data.px, None, data.horizon)

Target y: the rank (0-1) within that day's stock pool of the return over the next `horizon` trading days (rating-date
close to the later close). The features come from the official features table, which only uses data up to the close
the day before the rating date. The answer needs future prices, so the caller passes DataPortal(store, as_of=None): research only.
LightGBM is a research dependency, imported only when walk_forward is used.
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd
from quantlab.data.portal import DataPortal

HORIZON = 7
FIRST = "2008-01-02"
FIRST_TEST = 2012
TRAIN_EVERY = 5                      # when training, take one day out of every 5 trading days (answers of adjacent days overlap heavily)
ROUNDS = 300
TREES = dict(objective="regression", learning_rate=0.05, num_leaves=31, min_data_in_leaf=2000, feature_fraction=0.7,
             bagging_fraction=0.7, bagging_freq=1, lambda_l2=10.0, verbose=-1, num_threads=8, seed=0)


@dataclass
class Dataset:
    d: pd.DataFrame                  # long table: date, sid, the features, fwd, y, dn (which trading day)
    features: list[str]
    universe: pd.DataFrame           # wide table (boolean)
    px: pd.DataFrame                 # fully adjusted close prices, last price kept after delisting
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
                    "log_cap")                    # the 25 used by short_v1


def dataset(portal: DataPortal, horizon: int = HORIZON, first: str = FIRST, features=DEFAULT_FEATURES) -> Dataset:
    """Dataset for short-term research, **reading the official features table directly** (the daily grid of the features
    table): the stock pool and every feature are the same numbers the live daily scoring uses.
    Adding a feature = register it in quantlab/features/ and backfill the features table.

    One row per stock in that day's pool on each trading day: date, sid, the features (float32), fwd (return over the
    next `horizon` trading days; a single stock is capped within +-100%,
    not capped otherwise, kept as is), y (rank of fwd within that day's stock pool, 0-1), dn (which trading day). Days
    whose answer is not yet revealed (the last `horizon` days) are dropped.
    Days missing from the features table have no rows: first run ql admin features build to backfill the daily grid to first."""
    cols = list(features)
    have = set(portal.table("features", where="false").columns)
    missing = [c for c in cols if c not in have]
    if missing:
        raise KeyError(f"The features table has no columns {missing}. Register them in quantlab/features/, then backfill with ql admin features build")
    f = portal.table("features", ["date", "sid", "in_universe", *cols], where="grid = 'D' and date >= ?",
                     params=[pd.Timestamp(first).date()])
    if f.empty:
        raise ValueError(f"The daily grid of the features table has no rows after {first}: run ql admin features build --grid D --from {first} first")
    f["date"] = pd.to_datetime(f["date"])
    universe = f.pivot(index="date", columns="sid", values="in_universe").eq(True)   # missing = not in the pool
    close = portal.price_matrix("close", first=f["date"].min().date(), adjust="total")
    days = close.index.union(universe.index)
    px = close.reindex(days).ffill()                                         # after delisting keep the last price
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
    return Dataset(d, cols, universe, px, horizon)


def walk_forward(d: pd.DataFrame, cols: list[str], days: pd.DatetimeIndex, horizon: int = HORIZON, phase: int = 0,
                 trees: dict | None = None, rounds: int = ROUNDS, train_every: int = TRAIN_EVERY,
                 first_test: int = FIRST_TEST) -> pd.Series:
    """Rolling training: the model that scores year Y trains only on rating dates "whose answers were revealed before
    the first trading day of year Y" (one day out of every train_every days,
    phase decides which batch). Returns scores aligned to the rows of d; empty before the first_test year."""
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
    """A column of scores aligned to the rows of data.d -> wide table (rows = trading days, columns = sid). Cells
    without a score are empty."""
    score = score.reindex(data.d.index)
    ok = score.notna()
    long = pd.DataFrame({"date": data.d.loc[ok, "date"], "sid": data.d.loc[ok, "sid"], "s": score[ok]})
    return long.pivot(index="date", columns="sid", values="s").reindex(index=data.days, columns=data.sids)
