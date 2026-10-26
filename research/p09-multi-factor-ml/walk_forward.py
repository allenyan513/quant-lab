"""
walk_forward.py  (P9.1 - the arena: features, labels, walk-forward, baselines)
==============================================================================
Reads P6's monthly panel and P7's daily signals through P8 - no API calls.

    python walk_forward.py

    STEP 1  Features X and label y: what the models will see and predict
    STEP 2  Walk-forward: each month, train only on what was known then
    STEP 3  Baselines without machine learning - the scores to beat

Every model in P9 plays by the same rules: at the end of month t it may use
only months whose next-month return is already known, scores every eligible
stock, and is judged on the following month. The other P9 scripts import
`build`, `walk` and `evaluate` from here.
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p06-data"))
sys.path.insert(0, str(ROOT / "research" / "p08-single-factor"))
import single_factor as sf  # noqa: E402  (P8: the 18 factors, IC, Newey-West, trading)
import validate  # noqa: E402  (P6.4: ranking within (month, sector))

OUT = ROOT / "data" / "p9"
FEATURES = sf.NAMES                     # all 18 - no hand-picking (P4's honest version)
TEST_FROM = pd.Period("2023-01", "M")   # 24 months to learn from first; and exits complete (P6)

# Phase 1's core six (P4), picked on 2014-2018 data: OUT of sample here.
CORE6 = ["return_on_capital", "earnings_yield", "fcf_margin", "altman_z", "share_issuance",
         "dividend_yield"]
# P8's 'confirmed' factors - picked by looking at 2021-2026, test months
# included. Shown only as a hindsight reference: NOT a fair contestant.
HINDSIGHT = ["return_on_capital", "roa", "earnings_yield", "fcf_margin", "profitable",
             "share_issuance", "volatility_12m"]

# What to notice, written AFTER running.
DATA_NOTES = (
    "  -> Apple in one row: top of its sector on profit (+0.49), calm (+0.45),\n"
    "     but expensive (book-to-market -0.46) and the biggest (size -0.50:\n"
    "     'small is better' scores it last). A model has to weigh these.\n"
    "  -> Every feature lives on the same scale, -0.5 to +0.5, inside the\n"
    "     sector: no feature can dominate a model by its units, and sector\n"
    "     bets are out (P3). The label is a rank too, so one +900% month\n"
    "     cannot dominate the training."
)
WALK_NOTES = (
    "  -> The first model learns from 24 months (102k rows), the last from\n"
    "     67 (269k): the window expands, later models know more.\n"
    "  -> With a ONE-month label, purging means dropping just month t. With a\n"
    "     3-month label (9.6, quarterly) the last 3 months would have to go."
)
BASE_NOTES = (
    "  -> The bar for machine learning: IC-weighting, learned honestly, has\n"
    "     the best IC (+0.097, t 6.1). Long-short nets are small: +0.07 to\n"
    "     +0.35% a month after costs, Sharpe 0.05-0.24.\n"
    "  -> Combining barely beats ONE factor: low volatility alone has IC\n"
    "     +0.091. The factors overlap (the profit cluster, P7), and they all\n"
    "     point at the same Q1: volatile, loss-making micro-caps. Several\n"
    "     votes against the same stocks add little.\n"
    "  -> Hindsight does not even help: P8's 7 best (picked with these test\n"
    "     months in view) are no better than IC weights learned month by\n"
    "     month from the past. Picking factors after seeing the results\n"
    "     looks like skill, and is not.\n"
    "  -> All 18 equal-weighted has the largest gross spread (+0.95%) but\n"
    "     includes the fast signals: 25% turnover, net falls to +0.07%.\n"
    "     Phase 1's slow six keep the most (+0.35%, 9% turnover).\n"
    "  -> Q5 net vs all is ~0: long-only, the combinations add almost\n"
    "     nothing - the money is in avoiding (shorting) Q1, as in P8.\n"
    "  -> 44 test months cannot separate Sharpe ratios 0.1 apart (standard\n"
    "     error ~0.5, P5). Models will be compared on their monthly IC, the\n"
    "     more precise measure."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ===========================================================================
# STEP 1 - FEATURES AND LABEL
# ===========================================================================
def build() -> pd.DataFrame:
    """One row per eligible company-month: 18 features, a label, and what
    evaluation needs (sector, market cap, next month's return).

    X: each factor (theory's direction) as a percentile rank within its
       (month, sector), minus 0.5 -> from -0.5 (worst) to +0.5 (best).
       Missing = 0 (the middle), as in P4.
    y: next month's return, ranked the same way, minus 0.5. A rank, not the
       raw return: one +900% month would otherwise dominate the training
       (P5's lottery tickets), and the IC only cares about order anyway.
    """
    e = sf.load()
    keys = [e["month"], e["sector"]]
    x = validate.sector_rank(e[FEATURES] * sf.DIRECTION, keys) - 0.5
    y = validate.sector_rank(e[["ret_next"]], keys)["ret_next"] - 0.5
    d = e[["symbol", "ticker", "month", "sector", "mcap", "ret_next"]].copy()
    d[FEATURES] = x.fillna(0.0)
    d["y"] = y
    return d.reset_index(drop=True)


def show_data(d: pd.DataFrame) -> None:
    banner("STEP 1 - FEATURES X AND LABEL y: WHAT THE MODELS SEE AND PREDICT")
    months = d["month"].nunique()
    print(f"Rows (company-months): {len(d):,}; months: {months}; features: {len(FEATURES)}; "
          f"rows with a label: {d['y'].notna().mean():.1%}")
    test = d["month"] >= TEST_FROM
    print(f"Test months: {d.loc[test, 'month'].min()} to {d.loc[test, 'month'].max()} "
          f"({d.loc[test, 'month'].nunique()}), {test.sum():,} rows to score.\n")
    ex = d[(d["ticker"] == "AAPL") & (d["month"] == pd.Period("2024-06", "M"))]
    if len(ex):
        row = ex.iloc[0]
        print(f"One row - Apple, June 2024 (sector: {row['sector']}):\n")
        print(pd.DataFrame({"x": row[FEATURES].astype(float)}).T.to_string(
            float_format=lambda v: f"{v:+.2f}"))
        print(f"\n  y = {row['y']:+.2f}: Apple's July 2024 return ranked "
              f"{row['y'] + 0.5:.0%} of the way up its sector.")
    if DATA_NOTES:
        print(f"\nWhat to notice:\n{DATA_NOTES}")


# ===========================================================================
# STEP 2 - WALK-FORWARD
# ===========================================================================
def walk(d: pd.DataFrame, refit: int = 1):
    """Yield (test month, training rows, test rows) for every test month.

    At the end of month t we score stocks for month t+1. A row from month s
    has the label 'return in month s+1', known at the end of s+1. So at t
    the labels of months up to t-1 are known; month t's own label is not -
    it must be PURGED from training even though its features are known.
    The window EXPANDS: every earlier month stays in.

    refit = k: retrain only every k months, and reuse that model's training
    set in between (as a desk that retrains each quarter would).
    """
    months = sorted(d["month"].unique())
    tests = [m for m in months if m >= TEST_FROM]
    labelled = d[d["y"].notna()]
    for i, t in enumerate(tests):
        if i % refit == 0:
            fit_at = t
            train = labelled[labelled["month"] <= fit_at - 1]
        yield t, train, d[d["month"] == t]


def show_walk(d: pd.DataFrame) -> None:
    banner("STEP 2 - WALK-FORWARD: EACH MONTH, TRAIN ONLY ON WHAT WAS KNOWN THEN")
    rows = []
    for i, (t, train, test) in enumerate(walk(d)):
        if i in (0, 1, 2) or t == pd.Period("2026-08", "M"):
            rows.append({"decide at end of": str(t), "predict returns of": str(t + 1),
                         "train on months": f"{train['month'].min()} .. {train['month'].max()}",
                         "train rows": f"{len(train):,}", "score stocks": f"{len(test):,}"})
    print(pd.DataFrame(rows).to_string(index=False))
    print("\n  Month t itself is never in training: its label (month t+1's return)\n"
          "  is exactly what is being predicted.")
    if WALK_NOTES:
        print(f"\nWhat to notice:\n{WALK_NOTES}")


# ===========================================================================
# STEP 3 - BASELINES, AND HOW EVERY MODEL IS JUDGED
# ===========================================================================
def ic_series(scored: pd.DataFrame) -> pd.Series:
    """The score's within-sector Rank IC with next month's return, one per
    test month."""
    s = scored[scored["month"] >= TEST_FROM].reset_index(drop=True)
    keys = [s["month"], s["sector"]]
    x = validate.sector_rank(s[["score"]], keys)["score"]
    y = validate.sector_rank(s[["ret_next"]], keys)["ret_next"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.Series({m: x.loc[i].corr(y.loc[i], method="spearman")
                          for m, i in s.groupby("month").groups.items()})


def evaluate(scored: pd.DataFrame) -> dict:
    """Judge a score on the test months, as P8 judged a single factor:
    within-sector Rank IC with next month's return, then sector-neutral
    fifths held for a month, with P5's trading costs and borrow fee."""
    ic = ic_series(scored)
    s = scored[scored["month"] >= TEST_FROM].reset_index(drop=True)
    x = validate.sector_rank(s[["score"]], [s["month"], s["sector"]])["score"]
    q = np.ceil(x * 5).clip(1, 5)
    r = pd.DataFrame({"month": s["month"], "q": q, "r": s["ret_next"]}).dropna()
    by = r.groupby(["month", "q"])["r"].mean().unstack()
    by["all"] = r.groupby("month")["r"].mean()
    ok = s["ret_next"].notna()
    long = sf.leg_trading(s[ok], (q == 5)[ok])
    short = sf.leg_trading(s[ok], (q == 1)[ok])
    ls = (by[5] - by[1]).loc[long.index]
    net = ls - long["cost"] - short["cost"] - sf.BORROW_FEE / 12
    return {"IC": ic.mean(), "IC NW t": ic.mean() / sf.newey_west_se(ic, 3),
            "IC > 0": (ic > 0).mean(), "Q5-Q1": ls.mean(), "turnover":
            (long["turnover"].mean() + short["turnover"].mean()) / 2,
            "net": net.mean(), "net Sharpe": net.mean() / net.std() * np.sqrt(12),
            "Q5 net vs all": (by[5] - by["all"]).loc[long.index].sub(long["cost"]).mean()}


def table(results: dict[str, dict]) -> pd.DataFrame:
    t = pd.DataFrame(results).T
    pct = lambda v: f"{v * 100:+.2f}"
    print(t.to_string(formatters={"IC": "{:+.4f}".format, "IC NW t": "{:+.1f}".format,
                                  "IC > 0": "{:.0%}".format, "Q5-Q1": pct, "turnover": "{:.0%}".format,
                                  "net": pct, "net Sharpe": "{:+.2f}".format, "Q5 net vs all": pct}))
    return t


def feature_ic(d: pd.DataFrame) -> pd.DataFrame:
    """Each month's IC of every feature with the label (both already ranked
    within sectors) - what an IC-weighted model learns from."""
    lab = d[d["y"].notna()]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.DataFrame({m: lab.loc[i, FEATURES].corrwith(lab.loc[i, "y"], method="spearman")
                             for m, i in lab.groupby("month").groups.items()}).T


def baselines(d: pd.DataFrame) -> dict[str, pd.Series]:
    banner("STEP 3 - BASELINES WITHOUT MACHINE LEARNING: THE SCORES TO BEAT")
    scores = {
        "equal weight, Phase 1's 6": d[CORE6].mean(axis=1),
        "equal weight, all 18": d[FEATURES].mean(axis=1),
    }
    # IC weighting, learned walk-forward: at month t the weights are each
    # feature's average IC over the months already known (up to t-1). A
    # factor whose IC has been negative gets a negative weight - the data,
    # not the theory, decides its direction.
    fic = feature_ic(d)
    ic_w = pd.Series(np.nan, index=d.index)
    for t, train, test in walk(d):
        w = fic.loc[fic.index <= t - 1].mean()
        ic_w.loc[test.index] = test[FEATURES] @ w
    scores["IC-weighted, all 18 (learned)"] = ic_w
    scores["[hindsight] low volatility alone"] = d["volatility_12m"]
    scores["[hindsight] equal weight, P8's 7 best"] = d[HINDSIGHT].mean(axis=1)
    results = {name: evaluate(d.assign(score=s)) for name, s in scores.items()}
    print(f"Test months {TEST_FROM} to 2026-08. IC: within-sector Rank IC with next\n"
          "month's return. Q5-Q1, net, 'Q5 net vs all' in % a month, as in P8 (net =\n"
          "after P5's trading costs and a 2% yearly borrow fee).\n"
          "[hindsight] = chosen by looking at P8, which used these very test months.\n")
    table(results)
    if BASE_NOTES:
        print(f"\nWhat to notice:\n{BASE_NOTES}")
    return scores


def main() -> None:
    d = build()
    show_data(d)
    show_walk(d)
    scores = baselines(d)
    OUT.mkdir(parents=True, exist_ok=True)
    d.to_parquet(OUT / "xy.parquet")
    pd.DataFrame(scores).assign(month=d["month"], symbol=d["symbol"]).to_parquet(
        OUT / "scores_baselines.parquet")


if __name__ == "__main__":
    main()
