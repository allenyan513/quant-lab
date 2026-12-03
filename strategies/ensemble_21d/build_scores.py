"""Build data/mine/ensemble_21d_scores.parquet: out-of-sample ensemble scores the strategy reads (self.mine).

The engine cannot train a model inside a backtest yet (roadmap, Framework 1), so the scores are made here and saved as
your own data table. Everything except reading and saving data is in this file:
  data      the official features table (the 25 short_v1 features, daily grid, in_universe rows) and total-return
            closes, both through DataPortal; fwd = return over the next 21 trading days, y = its rank within the day
  lgbm      LightGBM on the 25 features as they are, target y (regression)
  logit     logistic regression C=0.1 on 10 features turned into day ranks, target = y above the day's median
  ensemble  average of the two scores' ranks within the day
Walk-forward: the models for year Y train only on rating days whose 21-day answer was known before Y starts (a gap of
21 trading days), one day in every 5, five samplings (phases) averaged. Both models use exactly the same training days.
Scores start in 2012. Each row is known after the close of its date (no known_date column), so the strategy can act on
it the next trading day at the earliest. Only rows in the day's top 30% by ensemble are kept, to keep the file small.

Run (about 20 minutes): uv run --with scikit-learn python strategies/ensemble_21d/build_scores.py
"""
import time

import lightgbm as lgb
import numpy as np
import pandas as pd
from quantlab.data import mine
from quantlab.data.portal import DataPortal
from quantlab.research.read import open_store
from sklearn.linear_model import LogisticRegression

H = 21                                   # horizon: trading days ahead
FIRST = "2008-01-02"                     # first day of the features table used
FIRST_TEST = 2012                        # first year that gets scores
EVERY = 5                                # train on one day in every 5 (answers of nearby days overlap); 5 phases averaged
KEEP = 0.30                              # rows kept: the day's top 30% by ensemble

FEATURES = ["ret_1d", "ret_3d", "ret_5d", "ret_10d", "reversal_1m", "ret_63d", "momentum_12_1", "rsi_14", "rsi_5",
            "ma_20", "ma_50", "ma_200", "high_52w", "range_20d", "vol_20d", "vol_60d", "volume_1d", "volume_5d",
            "down_volume_10d", "roic", "profit_stability", "gross_profitability", "sue", "earnings_yield", "log_cap"]
LOGIT_FEATURES = ["rsi_14", "momentum_12_1", "vol_20d", "volume_5d", "roic", "ret_1d", "profit_stability",
                  "gross_profitability", "sue", "log_cap"]
# Tree settings: deliberately the same values as Allen's short_v1, so the comparison with it is about the horizon,
# the yearly retraining and the ensemble, not about tuning
TREES = dict(objective="regression", learning_rate=0.05, num_leaves=31, min_data_in_leaf=2000, feature_fraction=0.7,
             bagging_fraction=0.7, bagging_freq=1, lambda_l2=10.0, verbose=-1, num_threads=8, seed=0)
ROUNDS = 300


def load(store) -> tuple[pd.DataFrame, pd.DatetimeIndex]:
    """One row per stock in the day's universe: date, sid, FEATURES, dn (trading day number), fwd, y.
    Days whose 21-day answer is not known yet are dropped."""
    portal = DataPortal(store, as_of=None)
    f = portal.table("features", ["date", "sid", "in_universe", *FEATURES], where="grid = 'D' and date >= ?",
                     params=[pd.Timestamp(FIRST).date()])
    f["date"] = pd.to_datetime(f["date"])
    close = portal.price_matrix("close", first=f["date"].min().date(), adjust="total")
    days = close.index.union(pd.DatetimeIndex(f["date"].unique()))
    sids = close.columns.union(pd.Index(f["sid"].unique()))
    px = close.reindex(index=days, columns=sids).ffill()           # after delisting keep the last price
    fwd = px.shift(-H) / px - 1
    d = f[f["in_universe"].astype(bool)].drop(columns="in_universe").reset_index(drop=True)
    d[FEATURES] = d[FEATURES].astype("float32")
    d["dn"] = d["date"].map(pd.Series(np.arange(len(days)), index=days)).to_numpy()
    d["fwd"] = fwd.to_numpy()[d["dn"].to_numpy(), fwd.columns.get_indexer(d["sid"])]
    d = d[np.isfinite(d["fwd"])].reset_index(drop=True)
    d["y"] = d.groupby("date")["fwd"].rank(pct=True).astype("float32")
    return d, days


def walk_forward(d: pd.DataFrame, days: pd.DatetimeIndex, phase: int) -> pd.DataFrame:
    """Scores of both models for every row from FIRST_TEST on, one phase. Each year gets fresh models trained on the
    same days: before that year's first trading day minus H, and dn % EVERY == phase."""
    x_logit = d.groupby("date")[LOGIT_FEATURES].rank(pct=True).fillna(0.5).astype("float32")
    up = (d["y"] > 0.5).astype(int)
    years = d["date"].dt.year
    out = pd.DataFrame(np.nan, index=d.index, columns=["lgbm", "logit"])
    for year in range(FIRST_TEST, int(years.max()) + 1):
        first_day = int(np.searchsorted(days, np.datetime64(f"{year}-01-01")))
        train = ((d["dn"] < first_day - H) & (d["dn"] % EVERY == phase)).to_numpy()
        test = (years == year).to_numpy()
        if not train.any() or not test.any():
            continue
        trees = lgb.train(TREES, lgb.Dataset(d.loc[train, FEATURES], d.loc[train, "y"]), ROUNDS)
        logit = LogisticRegression(C=0.1, max_iter=500).fit(x_logit[train], up[train])
        out.loc[test, "lgbm"] = trees.predict(d.loc[test, FEATURES])
        out.loc[test, "logit"] = logit.predict_proba(x_logit[test])[:, 1]
    return out


def main() -> None:
    t0 = time.time()
    store = open_store()
    d, days = load(store)
    print(f"data: {len(d):,} rows, {d['date'].min().date()} .. {d['date'].max().date()}, {time.time() - t0:.0f} s",
          flush=True)
    phases = [walk_forward(d, days, p) for p in range(EVERY)]
    print(f"models done, {time.time() - t0:.0f} s", flush=True)
    lgbm = pd.concat([p["lgbm"] for p in phases], axis=1).mean(axis=1)       # average of the 5 phases
    logit = pd.concat([p["logit"] for p in phases], axis=1).mean(axis=1)
    out = pd.DataFrame({"date": d["date"], "sid": d["sid"], "lgbm": lgbm, "logit": logit}).dropna()
    rank = lambda c: out.groupby("date")[c].rank(pct=True)   # noqa: E731
    out["ensemble"] = (rank("lgbm") + rank("logit")) / 2
    out["rank_pct"] = out.groupby("date")["ensemble"].rank(pct=True)
    out = out[out["rank_pct"] > 1 - KEEP].reset_index(drop=True)
    out[["lgbm", "logit", "ensemble", "rank_pct"]] = out[["lgbm", "logit", "ensemble", "rank_pct"]].astype("float32")
    mine.save("ensemble_21d_scores", out, store.root)
    print(f"saved {len(out):,} rows, {out['date'].min().date()} .. {out['date'].max().date()}, "
          f"{time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
