"""
lgbm.py  (P9.3 - gradient-boosted trees: LightGBM)
===================================================
Reads data/p9/xy.parquet and the scores of walk_forward.py and linear.py.

    python lgbm.py

    STEP 1  LightGBM, walk-forward, tuned inside each training window
    STEP 2  The leak: what random cross-validation would have promised
    STEP 3  Where could trees win? Depth 1 (no interactions) vs deeper
    STEP 4  Better than the linear models? Paired tests

A tree asks yes/no questions: "volatility rank below -0.3? then is the
profit rank below -0.2? ..." and gives each leaf an average y. Boosting
adds hundreds of small trees, each fixing the errors of the ones before.
What a linear model cannot do and trees can:
    non-linearity  a cliff at Q1 instead of a straight line (P8)
    interactions   'momentum matters only in small companies' - a tree
                   splits on size first, then on momentum
"""

from __future__ import annotations

import time

import lightgbm as lgb
import numpy as np
import pandas as pd

import linear
import walk_forward as wf

REFIT = 3              # retrain every 3 months (a quarterly desk); predict monthly
SEED = 7
BASE = dict(learning_rate=0.05, n_estimators=2000, subsample=0.8, subsample_freq=1,
            colsample_bytree=0.8, reg_lambda=1.0, n_jobs=8, verbose=-1, random_state=SEED)
# Small grid, chosen inside each training window by the validation IC.
# min_child_samples: a leaf must hold at least this many company-months -
# with one month's return mostly noise, small leaves would learn noise.
GRID = [dict(num_leaves=7, min_child_samples=1000),
        dict(num_leaves=31, min_child_samples=1000)]
DEPTHS = [1, 2, 4]     # STEP 3: max depth, fixed (no grid)

# What to notice, written AFTER running.
FIT_NOTES = (
    "  -> LightGBM does NOT beat the linear models: IC +0.095 vs +0.095 to\n"
    "     +0.097 (STEP 4: the gap is noise either way).\n"
    "  -> Early stopping keeps only 20-100 small trees (lr 0.05): past that,\n"
    "     the validation months stop improving. There is little to learn\n"
    "     beyond what a straight line already captures.\n"
    "  -> The 'best' setting flips between 7 and 31 leaves from refit to\n"
    "     refit - the same flat landscape as Ridge's alpha (9.2).\n"
    "  -> Validation IC sank to 0.06-0.08 in late 2025: a harder period for\n"
    "     every factor (P8: 2025 was the weakest year), not a model failure.\n"
    "  -> Long-only it is the worst so far (Q5 net vs all -0.34%): its edge,\n"
    "     like everyone's, is in Q1."
)
LEAK_NOTES = (
    "  -> Random rows promise IC +0.114; the honest walk-forward delivers\n"
    "     +0.095 and 73% good months. The 20% 'extra' is a leak.\n"
    "  -> It comes from the SAME MONTH, not from the future: with whole\n"
    "     months held out, the future may train the past and the IC is\n"
    "     +0.093 - no better than walk-forward. Random rows put 80% of a\n"
    "     month's stocks in training; every month has its own shared shock\n"
    "     (January 2021: junk rallied), and trees can recognise a month by\n"
    "     how its features combine - so they learn that month's winners and\n"
    "     'predict' the other 20%.\n"
    "  -> Why the future helps so little here: the factors worked about the\n"
    "     same way in every year (P8), so knowing 2025 says little new about\n"
    "     2023. In a period where a factor flipped, it would say a lot.\n"
    "  -> P1 taught the rule on yearly data; here is its price: an honest\n"
    "     score looks 20% worse than a careless one."
)
DEPTH_NOTES = (
    "  -> Depth 1, 2 and 4 all land at IC +0.095 to +0.096 - the linear\n"
    "     models' level. Neither the non-linear shape (depth 1 can draw P8's\n"
    "     cliff) nor interactions (depth 2, 4) add anything measurable.\n"
    "  -> The cliff is real (P8) but does not change the ORDER of stocks\n"
    "     much: a straight line already puts the worst stocks last. The IC\n"
    "     only sees the order."
)
PAIR_NOTES = (
    "  -> Every tree model vs every linear one: -0.002 to -0.001, |t| <= 0.8,\n"
    "     better in about half of the months. A coin toss.\n"
    "  -> Gu, Kelly & Xiu (2020) found trees and networks beat linear models\n"
    "     with 94 characteristics, 30,000 stocks and 60 years. With 18\n"
    "     features and 68 months, the extra flexibility finds nothing a\n"
    "     straight line has missed."
)


def fit_tree(train: pd.DataFrame, params: dict) -> tuple[lgb.LGBMRegressor, float, int]:
    """Early-stop on the last 12 months of the window, note that validation
    IC, then refit on the WHOLE window with the number of trees found."""
    cut = train["month"].max() - linear.VALID_MONTHS
    fit, val = train[train["month"] <= cut], train[train["month"] > cut]
    m = lgb.LGBMRegressor(**{**BASE, **params})
    m.fit(fit[wf.FEATURES], fit["y"], eval_X=(val[wf.FEATURES],), eval_y=(val["y"],),
          callbacks=[lgb.early_stopping(100, verbose=False)])
    trees = max(m.best_iteration_ or 1, 10)
    val_ic = linear.month_ic(m.predict(val[wf.FEATURES], num_iteration=trees), val)
    full = lgb.LGBMRegressor(**{**BASE, **params, "n_estimators": trees})
    full.fit(train[wf.FEATURES], train["y"])
    return full, val_ic, trees


def walk_trees(d: pd.DataFrame, grid: list[dict]) -> tuple[pd.Series, pd.DataFrame]:
    """Walk-forward with refits every REFIT months; at each refit keep the
    grid point with the best validation IC."""
    pred = pd.Series(np.nan, index=d.index)
    log, model, last_train = [], None, None
    for t, train, test in wf.walk(d, refit=REFIT):
        if train is not last_train:
            best = None
            for params in grid:
                m, ic, trees = fit_tree(train, params)
                if best is None or ic > best[1]:
                    best = (m, ic, trees, params)
            model, last_train = best[0], train
            log.append({"refit at": str(t), "leaves": best[3].get("num_leaves"),
                        "depth": best[3].get("max_depth", -1), "trees": best[2],
                        "val IC": best[1]})
        pred.loc[test.index] = model.predict(test[wf.FEATURES])
    return pred, pd.DataFrame(log)


# ===========================================================================
# STEP 1 - LIGHTGBM, WALK-FORWARD
# ===========================================================================
def run(d: pd.DataFrame) -> pd.Series:
    wf.banner("STEP 1 - LIGHTGBM, WALK-FORWARD, TUNED INSIDE EACH TRAINING WINDOW")
    start = time.time()
    pred, log = walk_trees(d, GRID)
    base = pd.read_parquet(wf.OUT / "scores_baselines.parquet")
    lin = pd.read_parquet(wf.OUT / "scores_linear.parquet")
    results = {"IC-weighted (9.1)": wf.evaluate(d.assign(score=base["IC-weighted, all 18 (learned)"])),
               "Ridge (9.2)": wf.evaluate(d.assign(score=lin["Ridge"])),
               "LightGBM": wf.evaluate(d.assign(score=pred))}
    print(f"Refit every {REFIT} months ({len(log)} refits, {time.time() - start:.0f}s). At each refit:\n"
          f"for each of {len(GRID)} settings, early-stop on the last {linear.VALID_MONTHS} months, keep the\n"
          "one with the best validation IC, refit it on the whole window.\n")
    wf.table(results)
    print("\nThe refits:\n")
    print(log.to_string(index=False, formatters={"val IC": "{:+.3f}".format}))
    if FIT_NOTES:
        print(f"\nWhat to notice:\n{FIT_NOTES}")
    return pred


# ===========================================================================
# STEP 2 - THE LEAK
# ===========================================================================
def leak(d: pd.DataFrame, honest: pd.Series) -> None:
    wf.banner("STEP 2 - THE LEAK: WHAT RANDOM CROSS-VALIDATION WOULD HAVE PROMISED")
    lab = d[d["y"].notna()]
    params = {**BASE, **GRID[0], "n_estimators": 300}
    rng = np.random.default_rng(SEED)
    out = {}
    # (a) random rows: 5 folds, any month can be in train and test
    # (b) random MONTHS: a month is wholly in train or in test, but the
    #     future still trains the past
    months = lab["month"].unique()
    month_fold = pd.Series(rng.integers(0, 5, len(months)), index=months)
    for name, fold in (("random rows", pd.Series(rng.integers(0, 5, len(lab)), index=lab.index)),
                       ("random months", lab["month"].map(month_fold))):
        pred = pd.Series(np.nan, index=d.index)
        for k in range(5):
            tr, te = lab[fold != k], lab[fold == k]
            m = lgb.LGBMRegressor(**params).fit(tr[wf.FEATURES], tr["y"])
            pred.loc[te.index] = m.predict(te[wf.FEATURES])
        out[f"5-fold CV, {name}"] = wf.ic_series(d.assign(score=pred))
    out["walk-forward (STEP 1)"] = wf.ic_series(d.assign(score=honest))
    t = pd.DataFrame({"IC on the test months": {k: v.mean() for k, v in out.items()},
                      "IC > 0": {k: (v > 0).mean() for k, v in out.items()}})
    print("Same model family, same test months (2023-01 .. 2026-08), three ways of\n"
          "deciding what the model may learn from:\n")
    print(t.to_string(formatters={"IC on the test months": "{:+.4f}".format, "IC > 0": "{:.0%}".format}))
    if LEAK_NOTES:
        print(f"\nWhat to notice:\n{LEAK_NOTES}")


# ===========================================================================
# STEP 3 - DEPTH: NON-LINEARITY VS INTERACTIONS
# ===========================================================================
def depth(d: pd.DataFrame) -> dict[str, pd.Series]:
    wf.banner("STEP 3 - WHERE COULD TREES WIN? DEPTH 1 (NO INTERACTIONS) VS DEEPER")
    preds, results = {}, {}
    for k in DEPTHS:
        grid = [dict(max_depth=k, num_leaves=2 ** k, min_child_samples=1000)]
        preds[f"depth {k}"], _ = walk_trees(d, grid)
        results[f"depth {k}"] = wf.evaluate(d.assign(score=preds[f"depth {k}"]))
    print("Depth 1: every tree asks ONE question - the model is a sum of separate\n"
          "curves, one per feature: non-linear, but no interactions. Depth 2 and 4\n"
          "can combine 2 and 4 features in one tree.\n")
    wf.table(results)
    if DEPTH_NOTES:
        print(f"\nWhat to notice:\n{DEPTH_NOTES}")
    return preds


# ===========================================================================
# STEP 4 - PAIRED TESTS
# ===========================================================================
def paired(d: pd.DataFrame, preds: dict[str, pd.Series]) -> None:
    wf.banner("STEP 4 - BETTER THAN THE LINEAR MODELS? PAIRED TESTS")
    base = pd.read_parquet(wf.OUT / "scores_baselines.parquet")
    lin = pd.read_parquet(wf.OUT / "scores_linear.parquet")
    refs = {"IC-weighted": wf.ic_series(d.assign(score=base["IC-weighted, all 18 (learned)"])),
            "Ridge": wf.ic_series(d.assign(score=lin["Ridge"]))}
    rows = {}
    for name, p in preds.items():
        ic = wf.ic_series(d.assign(score=p))
        for ref, r in refs.items():
            diff = ic - r
            rows[(name, ref)] = {"IC difference": diff.mean(),
                                 "NW t": diff.mean() / wf.sf.newey_west_se(diff, 3),
                                 "months better": (diff > 0).mean()}
    t = pd.DataFrame(rows).T
    t.index.names = ["model", "vs"]
    print("Monthly IC of the tree model minus that of the linear one, same stocks.\n")
    print(t.to_string(formatters={"IC difference": "{:+.4f}".format, "NW t": "{:+.1f}".format,
                                  "months better": "{:.0%}".format}))
    if PAIR_NOTES:
        print(f"\nWhat to notice:\n{PAIR_NOTES}")


def main() -> None:
    d = pd.read_parquet(wf.OUT / "xy.parquet")
    pred = run(d)
    leak(d, pred)
    by_depth = depth(d)
    paired(d, {"LightGBM (tuned)": pred, **by_depth})
    pd.DataFrame({"LightGBM": pred, **by_depth}).assign(month=d["month"], symbol=d["symbol"]).to_parquet(
        wf.OUT / "scores_lgbm.parquet")


if __name__ == "__main__":
    main()
