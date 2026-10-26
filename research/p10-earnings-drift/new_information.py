"""
new_information.py  (P10.4 - is the earnings surprise NEW information?)
========================================================================
No API calls: reads P9's features (data/p9/xy.parquet), P9's IC-weighted
score and 10.2's monthly signals.

    python new_information.py

    STEP 1  Correlation with the 18 factors - a new story, or momentum again?
    STEP 2  What is left after the 18 factors? IC of the residual
    STEP 3  Does it improve P9's model? 18 vs 19 vs 21 features, paired tests

A signal can predict returns and still add nothing: if it only repeats what
the 18 factors already say, a model that has them gains nothing from it.
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p09-multi-factor-ml"))
import walk_forward as wf  # noqa: E402  (P9: features, walk-forward, ic_series, Newey-West)

NEW = ["SUE", "rev_surprise", "EAR"]
BIG = 1e9

# What to notice, written AFTER running.
CORR_NOTES = (
    "  -> A NEW story, clearly: SUE's average |correlation| with the 18 is\n"
    "     0.06 - a quarter of what the 18 share among themselves (0.24), and\n"
    "     far below momentum's 0.21. Its closest ties are mild: earnings\n"
    "     yield +0.13, ROA +0.11, momentum +0.11. With P9's score: +0.07.\n"
    "  -> EAR's strongest tie is short-term reversal (-0.20): a stock that\n"
    "     jumped on its announcement had a big last-month return."
)
RESID_NOTES = (
    "  -> The 18 factors explain only 6-7% of SUE's cross-section, yet\n"
    "     removing that small part halves its IC (kept 52-54%): the bit of\n"
    "     SUE that overlaps profitability and momentum is the bit that\n"
    "     predicts best. What is truly new: IC +0.010 (t 2.6) among all\n"
    "     stocks, +0.009 (t 1.9) among $1B+.\n"
    "  -> Revenue surprise and EAR add nothing new among $1B+ companies\n"
    "     (residual ~0); among all stocks a little."
)
ADD_NOTES = (
    "  -> Adding SUE helps, reliably but barely: +0.0005 of IC (t 3.1,\n"
    "     better in 68% of months) among all stocks, +0.0012 (t 3.0, 68%)\n"
    "     among $1B+. Real - and tiny.\n"
    "  -> The formula predicted it. Two independent signals combine as\n"
    "     sqrt(IC1^2 + IC2^2): sqrt(0.097^2 + 0.010^2) = 0.0975, i.e. +0.0005.\n"
    "     An independent signal with IC 0.010 cannot move a 0.097 composite.\n"
    "  -> And IC weighting gives SUE little say anyway (14th of 21): weights\n"
    "     follow each feature's IC, and 18 correlated factors with ICs near\n"
    "     0.1 swamp one at 0.02. Among $1B+, where the old factors are weak,\n"
    "     SUE ranks higher (11th) and adds more.\n"
    "  -> So in IC terms SUE is a footnote. But 10.3 found it does what the\n"
    "     composite cannot: a long-only Q5 among $10B+ that beat the\n"
    "     universe. The IC averages ALL ranks; a long-only fund only owns the\n"
    "     top fifth. 10.5 tests the portfolios, walk-forward, on 2023 on."
)


def load() -> pd.DataFrame:
    d = pd.read_parquet(wf.OUT / "xy.parquet")
    s = pd.read_parquet(ROOT / "data" / "p10" / "signals_monthly.parquet",
                        columns=["symbol", "month", "SUE", "revenue", "EAR"]).rename(columns={"revenue": "rev_surprise"})
    d = d.merge(s, on=["symbol", "month"], how="left")
    # The new signals become features the same way as the 18 (9.1): rank
    # within (month, sector), minus 0.5; missing = 0, the middle.
    ranks = wf.validate.sector_rank(d[NEW], [d["month"], d["sector"]]) - 0.5
    for c in NEW:
        d[f"has_{c}"] = d[c].notna() & ranks[c].notna()
        d[c] = ranks[c].fillna(0.0)
    d["score_P9"] = pd.read_parquet(wf.OUT / "scores_baselines.parquet")["IC-weighted, all 18 (learned)"]
    return d


def monthly_corr(d: pd.DataFrame, a: list[str], b: list[str], mask: pd.Series) -> pd.DataFrame:
    """Rank correlation of columns a with columns b, each month, averaged."""
    x = d[mask]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = x.groupby("month")[list(dict.fromkeys(a + b))].corr(method="spearman")
    return c.groupby(level=1).mean().loc[a, b]


# ===========================================================================
# STEP 1 - CORRELATION
# ===========================================================================
def correlations(d: pd.DataFrame) -> None:
    wf.banner("STEP 1 - CORRELATION WITH THE 18 FACTORS: A NEW STORY, OR MOMENTUM AGAIN?")
    rows = {}
    for c in NEW:
        m = d[f"has_{c}"]
        corr = monthly_corr(d, [c], wf.FEATURES, m).loc[c]
        top = corr.abs().sort_values(ascending=False).index[:3]
        rows[c] = {"avg |corr| with the 18": corr.abs().mean(), "largest": ", ".join(f"{f} {corr[f]:+.2f}" for f in top)}
        rows[c]["with P9's score"] = monthly_corr(d, [c], ["score_P9"], m & (d["month"] >= wf.TEST_FROM)).iloc[0, 0]
    t = pd.DataFrame(rows).T
    fac = monthly_corr(d, wf.FEATURES, wf.FEATURES, d["has_SUE"]).to_numpy()
    print("Within-sector rank correlations, averaged over months (only company-months\n"
          "that have the signal). For scale: the 18 factors correlate "
          f"{np.abs(fac[~np.eye(len(fac), dtype=bool)]).mean():.2f} on average\n"
          "with each other; P7 found momentum, the most separate, at 0.21.\n")
    print(t.to_string(formatters={"avg |corr| with the 18": "{:.2f}".format, "with P9's score": "{:+.2f}".format}))
    print("\nAmong the three new signals:\n")
    print(monthly_corr(d, NEW, NEW, d["has_SUE"] & d["has_EAR"]).to_string(float_format=lambda v: f"{v:+.2f}"))
    if CORR_NOTES:
        print(f"\nWhat to notice:\n{CORR_NOTES}")


# ===========================================================================
# STEP 2 - THE RESIDUAL
# ===========================================================================
def residual(d: pd.DataFrame) -> None:
    wf.banner("STEP 2 - WHAT IS LEFT AFTER THE 18 FACTORS? IC OF THE RESIDUAL")
    rows = {}
    for c in NEW:
        part = d[d[f"has_{c}"]].copy()
        # Each month: regress the signal on the 18 factors across stocks; keep
        # what they cannot explain.
        res = pd.Series(np.nan, index=part.index)
        for _, g in part.groupby("month"):
            X = np.column_stack([np.ones(len(g)), g[wf.FEATURES].to_numpy()])
            beta, *_ = np.linalg.lstsq(X, g[c].to_numpy(), rcond=None)
            res.loc[g.index] = g[c].to_numpy() - X @ beta
        part["resid"] = res
        for uni, mask in (("all eligible", part["mcap"] > 0), ("$1B+", part["mcap"] >= BIG)):
            u = part[mask]
            raw = wf.ic_series(u.assign(score=u[c]).assign(month=u["month"]))
            rs = wf.ic_series(u.assign(score=u["resid"]))
            r2 = 1 - u["resid"].var() / u[c].var()
            rows[(c, uni)] = {"IC raw": raw.mean(), "IC residual": rs.mean(),
                              "residual NW t": rs.mean() / wf.sf.newey_west_se(rs, 3),
                              "kept": rs.mean() / raw.mean(), "R2 by the 18": r2}
    t = pd.DataFrame(rows).T
    t.index.names = ["signal", "universe"]
    print(f"Test months {wf.TEST_FROM} .. 2026-08 (wf.ic_series), within-sector IC. 'R2 by the\n"
          "18': how much of the signal's cross-section the 18 factors explain.\n")
    print(t.to_string(formatters={"IC raw": "{:+.4f}".format, "IC residual": "{:+.4f}".format,
                                  "residual NW t": "{:+.1f}".format, "kept": "{:.0%}".format,
                                  "R2 by the 18": "{:.0%}".format}))
    if RESID_NOTES:
        print(f"\nWhat to notice:\n{RESID_NOTES}")


# ===========================================================================
# STEP 3 - DOES IT IMPROVE P9'S MODEL?
# ===========================================================================
def ic_weighted(d: pd.DataFrame, features: list[str], learn: pd.Series) -> pd.Series:
    """P9's IC weighting, walk-forward: weights = each feature's mean monthly
    IC (with next month's return) over the months already known, learned on
    the rows in `learn` (all stocks, or only $1B+)."""
    lab = d[learn & d["y"].notna()]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fic = pd.DataFrame({m: lab.loc[i, features].corrwith(lab.loc[i, "ret_next"], method="spearman")
                            for m, i in lab.groupby("month").groups.items()}).T
    score = pd.Series(np.nan, index=d.index)
    for t, _, test in wf.walk(d):
        score.loc[test.index] = test[features] @ fic.loc[fic.index <= t - 1].mean()
    return score


def improve(d: pd.DataFrame) -> None:
    wf.banner("STEP 3 - DOES IT IMPROVE P9'S MODEL? 18 VS 19 VS 21 FEATURES, PAIRED TESTS")
    sets = {"18 (P9)": wf.FEATURES, "18 + SUE": wf.FEATURES + ["SUE"], "18 + all 3": wf.FEATURES + NEW}
    rows = {}
    for uni, mask in (("all eligible", d["mcap"] > 0), ("$1B+", d["mcap"] >= BIG)):
        scores = {k: ic_weighted(d, f, mask) for k, f in sets.items()}
        u = d[mask]
        ics = {k: wf.ic_series(u.assign(score=s[mask])) for k, s in scores.items()}
        for k in sets:
            diff = ics[k] - ics["18 (P9)"]
            rows[(uni, k)] = {"IC": ics[k].mean(), "IC NW t": ics[k].mean() / wf.sf.newey_west_se(ics[k], 3),
                              "vs 18": diff.mean(),
                              "vs 18, NW t": diff.mean() / wf.sf.newey_west_se(diff, 3) if k != "18 (P9)" else np.nan,
                              "months better": (diff > 0).mean() if k != "18 (P9)" else np.nan}
        w = d.loc[mask & d["y"].notna()].groupby("month")[sets["18 + all 3"]].apply(
            lambda g: g.corrwith(d.loc[g.index, "ret_next"], method="spearman")).mean()
        rows[(uni, "18 + all 3")]["SUE weight rank"] = f"{int((w > w['SUE']).sum()) + 1} of {len(w)}"
    t = pd.DataFrame(rows).T
    t.index.names = ["universe", "features"]
    print(f"Walk-forward IC weighting as in P9 (test {wf.TEST_FROM} .. 2026-08). For $1B+ the\n"
          "weights are learned and the IC is measured among $1B+ companies only.\n"
          "'vs 18': monthly IC minus the 18-feature model's, same stocks (paired).\n")
    print(t.to_string(formatters={"IC": "{:+.4f}".format, "IC NW t": "{:+.1f}".format, "vs 18": "{:+.4f}".format,
                                  "vs 18, NW t": lambda v: "" if pd.isna(v) else f"{v:+.1f}",
                                  "months better": lambda v: "" if pd.isna(v) else f"{v:.0%}",
                                  "SUE weight rank": lambda v: "" if pd.isna(v) else v}))
    if ADD_NOTES:
        print(f"\nWhat to notice:\n{ADD_NOTES}")


def main() -> None:
    d = load()
    correlations(d)
    residual(d)
    improve(d)


if __name__ == "__main__":
    main()
