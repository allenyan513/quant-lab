"""
linear.py  (P9.2 - linear models: OLS, Ridge, Lasso)
=====================================================
Reads data/p9/xy.parquet and the baselines from walk_forward.py (run it first).

    python linear.py

    STEP 1  Three linear models, walk-forward, refit every month
    STEP 2  Better than IC weighting? A paired test, month by month
    STEP 3  What did they learn? Coefficients next to the IC weights

All three predict y (next month's return rank in its sector) as

    y = w1 * x1 + w2 * x2 + ... + w18 * x18

and differ only in how they pick the weights w:
    OLS    minimise the squared error, nothing else
    Ridge  ... plus alpha * sum(w^2): big weights cost, so they shrink
           together (P4: with a huge alpha this becomes IC weighting)
    Lasso  ... plus alpha * sum(|w|): small weights are pushed to exactly
           0 - the model drops features
Ridge's and Lasso's alpha is chosen inside each training window (STEP 1).
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import Lasso, LinearRegression, Ridge

import walk_forward as wf

VALID_MONTHS = 12      # the last 12 months of each training window choose alpha
# Ridge's penalty grows with the sample (alpha * sum w^2 vs a sum over n
# rows), so its grid is alpha / n; sklearn's Lasso already divides by n.
RIDGE_GRID = [1e-4, 1e-3, 1e-2, 1e-1, 1, 10, 100]
LASSO_GRID = [1e-6, 1e-5, 3e-5, 1e-4, 3e-4, 1e-3, 3e-3]

# What to notice, written AFTER running.
FIT_NOTES = (
    "  -> All three land on the IC-weighted baseline: IC +0.116 to +0.117.\n"
    "     Learning the weights by regression adds nothing to the IC.\n"
    "  -> Ridge's alpha jumps around the whole grid (0.01 to 100 x n) from\n"
    "     month to month: the validation IC barely changes with alpha - a\n"
    "     flat landscape, so the choice is noise. At its largest, Ridge is IC\n"
    "     weighting (P4); at its smallest, OLS. Both score the same.\n"
    "  -> OLS and Lasso trade more (21% vs 14%) and so earn a larger gross\n"
    "     spread; their nets (+1.1-1.2%) look better, but 44 months cannot\n"
    "     tell Sharpe ratios 0.1-0.2 apart."
)
PAIR_NOTES = (
    "  -> OLS, Ridge and Lasso vs IC weighting: +0.000 to +0.001, t 0.0 to\n"
    "     0.5 - no difference at all.\n"
    "  -> But the paired test CAN see a difference when there is one: Phase\n"
    "     1's fixed six are worse than learned weights by 0.013 (t -3.5,\n"
    "     worse in 73% of months). Learning from recent data helps; HOW you\n"
    "     learn (OLS / Ridge / Lasso / IC average) does not."
)
COEF_NOTES = (
    "  -> Same predictions, different weights (correlation only ~0.6). A\n"
    "     regression asks 'what does this feature add, GIVEN the others?',\n"
    "     the IC asks 'what does it say ALONE?':\n"
    "     - the profit cluster: alone, five measures each look good; together\n"
    "       they repeat each other, so OLS keeps FCF margin and return on\n"
    "       capital and gives 'profitable', gross profitability and dividend\n"
    "       yield ~0. Lasso drops them in 80-90% of refits.\n"
    "     - VALUE comes back: book-to-market has IC ~0 alone but one of the\n"
    "       largest weights together (+0.12). Cheap stocks are more often\n"
    "       unprofitable and volatile (its score correlates -0.2 with the\n"
    "       profit measures, -0.12 with low volatility), which hides the\n"
    "       value effect; with quality and volatility held fixed, cheap beats\n"
    "       expensive (Asness, Frazzini & Pedersen 2019: value and quality\n"
    "       work better together). Sales-to-price also rises (+0.04 -> +0.11)\n"
    "       but is ~uncorrelated with quality: that story does not explain it.\n"
    "     - momentum doubles (+0.10 vs +0.05): its story is separate (P7),\n"
    "       so little of it is already counted.\n"
    "  -> Why the IC does not move: with correlated features many weight\n"
    "     vectors rank stocks almost the same way - the 'flat maximum'\n"
    "     (Dawes 1979) behind P4's 1/N puzzle."
)


def month_ic(pred: np.ndarray, rows: pd.DataFrame) -> float:
    """Mean monthly rank correlation of a prediction with y - the quick
    version used to choose alpha (y is already a within-sector rank)."""
    d = pd.DataFrame({"p": pred, "y": rows["y"].to_numpy(), "m": rows["month"].to_numpy()})
    return d.groupby("m")[["p", "y"]].corr(method="spearman").xs("p", level=1)["y"].mean()


def choose_alpha(make, grid: list[float], train: pd.DataFrame, scale: float) -> float:
    """Fit on the training window minus its last 12 months, score those 12
    months, keep the alpha with the best IC. Time order is kept: the
    validation months come AFTER the months the model learns from."""
    cut = train["month"].max() - VALID_MONTHS
    fit, val = train[train["month"] <= cut], train[train["month"] > cut]
    best, best_ic = grid[0], -np.inf
    for a in grid:
        m = make(a * scale).fit(fit[wf.FEATURES], fit["y"])
        ic = month_ic(m.predict(val[wf.FEATURES]), val)
        if ic > best_ic:
            best, best_ic = a, ic
    return best


# ===========================================================================
# STEP 1 - THREE LINEAR MODELS, WALK-FORWARD
# ===========================================================================
def run(d: pd.DataFrame) -> tuple[dict[str, pd.Series], dict[str, pd.DataFrame]]:
    wf.banner("STEP 1 - THREE LINEAR MODELS, WALK-FORWARD, REFIT EVERY MONTH")
    preds = {k: pd.Series(np.nan, index=d.index) for k in ("OLS", "Ridge", "Lasso")}
    coefs = {k: {} for k in preds}
    alphas = {"Ridge": {}, "Lasso": {}}
    makers = {
        "OLS": lambda a: LinearRegression(),
        "Ridge": lambda a: Ridge(alpha=a),
        "Lasso": lambda a: Lasso(alpha=a, max_iter=5000),
    }
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        for t, train, test in wf.walk(d):
            for name, make in makers.items():
                scale = len(train) if name == "Ridge" else 1.0
                a = 0.0
                if name != "OLS":
                    grid = RIDGE_GRID if name == "Ridge" else LASSO_GRID
                    a = choose_alpha(make, grid, train, scale if name == "Ridge" else 1.0)
                    alphas[name][t] = a
                m = make(a * (len(train) if name == "Ridge" else 1.0)).fit(train[wf.FEATURES], train["y"])
                preds[name].loc[test.index] = m.predict(test[wf.FEATURES])
                coefs[name][t] = pd.Series(m.coef_, index=wf.FEATURES)
    base = pd.read_parquet(wf.OUT / "scores_baselines.parquet")
    results = {"IC-weighted (9.1 baseline)": wf.evaluate(d.assign(score=base["IC-weighted, all 18 (learned)"]))}
    results.update({n: wf.evaluate(d.assign(score=p)) for n, p in preds.items()})
    print(f"Test months {wf.TEST_FROM} to 2026-08, refit every month on all earlier months.\n"
          f"alpha chosen each month on the last {VALID_MONTHS} months of the training window.\n")
    wf.table(results)
    a = pd.DataFrame(alphas)
    print("\nChosen alpha over the 44 refits (Ridge: alpha / n; Lasso: sklearn's alpha):")
    for name in a:
        print(f"  {name}: " + ", ".join(f"{v:g} x{n}" for v, n in a[name].value_counts().sort_index().items()))
    if FIT_NOTES:
        print(f"\nWhat to notice:\n{FIT_NOTES}")
    return preds, {k: pd.DataFrame(v).T for k, v in coefs.items()}


# ===========================================================================
# STEP 2 - A PAIRED TEST
# ===========================================================================
def paired(d: pd.DataFrame, preds: dict[str, pd.Series]) -> pd.DataFrame:
    wf.banner("STEP 2 - BETTER THAN IC WEIGHTING? A PAIRED TEST, MONTH BY MONTH")
    base = pd.read_parquet(wf.OUT / "scores_baselines.parquet")
    ref = wf.ic_series(d.assign(score=base["IC-weighted, all 18 (learned)"]))
    rows = {}
    for name, p in {"equal weight, Phase 1's 6": base["equal weight, Phase 1's 6"], **preds}.items():
        diff = wf.ic_series(d.assign(score=p)) - ref
        rows[name] = {"IC minus IC-weighted": diff.mean(),
                      "NW t": diff.mean() / wf.sf.newey_west_se(diff, 3),
                      "months better": (diff > 0).mean()}
    t = pd.DataFrame(rows).T
    print("Each month: this model's IC minus the IC-weighted baseline's, on the same\n"
          "stocks. The noise that hits both (a bad month for every factor) cancels,\n"
          "so a small but steady edge can show up - or not.\n")
    print(t.to_string(formatters={"IC minus IC-weighted": "{:+.4f}".format, "NW t": "{:+.1f}".format,
                                  "months better": "{:.0%}".format}))
    if PAIR_NOTES:
        print(f"\nWhat to notice:\n{PAIR_NOTES}")
    return t


# ===========================================================================
# STEP 3 - WHAT DID THEY LEARN?
# ===========================================================================
def learned(d: pd.DataFrame, coefs: dict[str, pd.DataFrame]) -> pd.DataFrame:
    wf.banner("STEP 3 - WHAT DID THEY LEARN? COEFFICIENTS NEXT TO THE IC WEIGHTS")
    fic = wf.feature_ic(d)
    last = coefs["OLS"].index.max()
    ic_w = fic.loc[fic.index <= last - 1].mean()
    t = pd.DataFrame({name: c.loc[last] for name, c in coefs.items()})
    t.insert(0, "IC weight", ic_w)
    # Put every column on one scale: each model's weights divided by the
    # sum of their absolute values (only the PROPORTIONS matter for ranking).
    t = t / t.abs().sum()
    t["Lasso zero in"] = (coefs["Lasso"].abs() < 1e-12).mean()
    t = t.sort_values("IC weight", ascending=False)
    print(f"The last refit (trained on 2021-01 .. {last - 1}). Each column scaled so its\n"
          "absolute weights add up to 1 - a ranking only depends on the proportions.\n"
          "'Lasso zero in': share of the 44 refits where Lasso dropped the feature.\n")
    print(t.to_string(formatters={**{c: "{:+.3f}".format for c in t.columns[:-1]},
                                  "Lasso zero in": "{:.0%}".format}))
    r = t.drop(columns="Lasso zero in").corr()["IC weight"]
    print("\nCorrelation of each model's weights with the IC weights: "
          + ", ".join(f"{k} {v:+.2f}" for k, v in r.drop("IC weight").items()))
    if COEF_NOTES:
        print(f"\nWhat to notice:\n{COEF_NOTES}")
    return t


def main() -> None:
    d = pd.read_parquet(wf.OUT / "xy.parquet")
    preds, coefs = run(d)
    paired(d, preds)
    learned(d, coefs)
    pd.DataFrame(preds).assign(month=d["month"], symbol=d["symbol"]).to_parquet(
        wf.OUT / "scores_linear.parquet")


if __name__ == "__main__":
    main()
