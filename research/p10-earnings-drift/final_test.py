"""
final_test.py  (P10.5 - does the earnings surprise fix the long-only portfolio?)
=================================================================================
No API calls: P9's features and score, 10.2's signals, P9's portfolio
simulator (drifting weights, P5's costs) and P7's French factors.

    python final_test.py

    STEP 1  20 portfolios, fixed in advance: 5 scores x 2 universes x 2 weightings
    STEP 2  Is it known factors? Fama-French 5 + momentum on the active returns
    STEP 3  How sure? Year by year, rebalancing, and the multiple-testing count

All are LONG-ONLY: buy the best fifth (Q5) within each sector of the
universe, rebalance MONTHLY (SUE fades after two months, 10.3), pay P5's
costs; benchmark = every company in the universe held the same way.
Decisions 2023-01 .. 2026-08 (P9's test months), returns 2023-02 .. 2026-09.
Every portfolio below was fixed before running - all are reported.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p09-multi-factor-ml"))
sys.path.insert(0, str(HERE))
import backtest as bt  # noqa: E402  (P9.6: simulate, long_only, stats, hac_ols)
import new_information as ni  # noqa: E402  (10.4: features incl. SUE)
import walk_forward as wf  # noqa: E402

# Sector groups need 10 companies (not 30) to be cut into fifths: some
# sectors have fewer than 30 companies worth $10B+ (as in P9.7).
wf.validate.MIN_GROUP = 10
UNIVERSES = {"$1B+": 1e9, "$10B+": 1e10}
WEIGHTINGS = {"equal": "equal", "size": "size"}

# What to notice, written AFTER running.
PORT_NOTES = (
    "  -> SUE alone, equal-weighted, beats its benchmark in BOTH universes:\n"
    "     +0.32% a month among $1B+ (t 2.0), +0.51% among $10B+ (t 2.9; ahead\n"
    "     in 70% of months). P9's 18-feature score trails in all 4 cells.\n"
    "  -> But size-weighted, SUE alone does nothing (+0.15, t 0.4; -0.10 among\n"
    "     $10B+): its edge is in the many 'smaller' big companies, not in the\n"
    "     few giants that dominate a size-weighted portfolio.\n"
    "  -> There, return on capital alone works (+0.34 / +0.51, t 1.9 / 2.2,\n"
    "     only 31-42% turnover): among the giants, quality paid.\n"
    "  -> SUE + return on capital is positive in all 4 cells (+0.19 to +0.37)\n"
    "     but never strong: two halves that each work in a different place.\n"
    "  -> Adding SUE turns P9's score from negative to positive in all 4.\n"
    "  -> THE TRAP - which benchmark? SUE's equal-weighted Q5 earned +18.3% a\n"
    "     year among $10B+, against +11.7% for the equal-weighted universe -\n"
    "     and +20.4% for the SIZE-weighted one (what an S&P-style index fund\n"
    "     earned). It beat equal weighting by a lot and still trailed simply\n"
    "     holding the giants. Both comparisons are true; which one matters\n"
    "     depends on what the investor would hold instead."
)
FACTOR_NOTES = (
    "  -> SUE's active return is mostly NOT known factors: R2 0.51 ($1B+) and\n"
    "     0.19 ($10B+); alpha +0.22% a month (t 2.2) and +0.35% (t 1.8). It\n"
    "     even leans slightly AGAINST momentum (-0.08, t -3.3): not momentum\n"
    "     in disguise.\n"
    "  -> P9's score is the opposite: R2 0.72-0.85, a profitability tilt\n"
    "     (RMW +0.33 to +0.34, t 8-11) and low market risk, alpha ~0 - the\n"
    "     same story as 9.6/9.7."
)
SURE_NOTES = (
    "  -> SUE alone was ahead in EVERY year, in both universes (+0.12 to\n"
    "     +0.98% a month); P9's score was behind in 2025 and (among $1B+) 2026.\n"
    "  -> Quarterly rebalancing did as well as monthly (+0.40 / +0.53) with a\n"
    "     third less trading - better than 10.3's decay suggested. The\n"
    "     quarterly dates (Jan, Apr, Jul, Oct ends) fall just after most\n"
    "     earnings seasons begin; P9.6 showed how much such timing can matter.\n"
    "  -> 4 of 20 portfolios pass t > 2 and none passes t > 3, where luck alone\n"
    "     would give about 1 and 0. More than chance - not overwhelming.\n"
    "  -> Honest limits: the signal was chosen from the literature BEFORE\n"
    "     looking (PEAD, 1968 onward), but the 'SUE alone' portfolio came\n"
    "     after 10.3 had looked at 2021-2026, test months included. 44\n"
    "     months. The proof that cannot be faked is forward: paper trading."
)


def scores(d: pd.DataFrame) -> dict[str, pd.Series]:
    """The five scores, all fixed before the test. Every input is already a
    within-sector rank from -0.5 to +0.5 (missing = 0); P9's score is turned
    into the same scale (its rank within the month) before blending."""
    p9 = d["score_P9"].groupby(d["month"]).rank(pct=True) - 0.5
    return {
        "P9 score (18 features)": d["score_P9"],
        "SUE alone": d["SUE"],
        "return on capital alone": d["return_on_capital"],
        "SUE + return on capital": d["SUE"] + d["return_on_capital"],
        "P9 score + SUE": p9 + d["SUE"],
    }


# ===========================================================================
# STEP 1 - THE 20 PORTFOLIOS
# ===========================================================================
def portfolios(d: pd.DataFrame, full: pd.DataFrame) -> dict[tuple, pd.DataFrame]:
    wf.banner("STEP 1 - 20 PORTFOLIOS, FIXED IN ADVANCE: 5 SCORES x 2 UNIVERSES x 2 WEIGHTINGS")
    s = scores(d)
    test = d["month"] >= wf.TEST_FROM
    runs, rows = {}, {}
    for uni, cut in UNIVERSES.items():
        for wname, weighting in WEIGHTINGS.items():
            for name, score in s.items():
                data = d[test & (d["mcap"] >= cut)].assign(score=score)
                r = bt.long_only(data, full, 1, weighting)
                runs[(uni, wname, name)] = r
                act = r["net"]
                rows[(uni, wname, name)] = {
                    "Q5 net / year": (1 + r["Q5 net"]).prod() ** (12 / len(r)) - 1,
                    "bench / year": (1 + r["benchmark"]).prod() ** (12 / len(r)) - 1,
                    "active net": act.mean(), "NW t": act.mean() / wf.sf.newey_west_se(act, 3),
                    "info ratio": act.mean() / act.std() * np.sqrt(12),
                    "months ahead": (act > 0).mean(),
                    "turnover / year": r["turnover"].sum() / len(r) * 12}
    t = pd.DataFrame(rows).T
    t.index.names = ["universe", "weighting", "score"]
    print(f"Long-only Q5, monthly rebalancing, after costs; returns {min(r.index)} .. {max(r.index)}\n"
          f"({len(r)} months). active net = Q5 minus its benchmark, % a month (NW t).\n")
    print(t.to_string(formatters={"Q5 net / year": "{:+.1%}".format, "bench / year": "{:+.1%}".format,
                                  "active net": lambda v: f"{v * 100:+.2f}", "NW t": "{:+.1f}".format,
                                  "info ratio": "{:+.2f}".format, "months ahead": "{:.0%}".format,
                                  "turnover / year": "{:.0%}".format}))
    if PORT_NOTES:
        print(f"\nWhat to notice:\n{PORT_NOTES}")
    return runs


# ===========================================================================
# STEP 2 - KNOWN FACTORS?
# ===========================================================================
def known_factors(runs: dict[tuple, pd.DataFrame]) -> None:
    wf.banner("STEP 2 - IS IT KNOWN FACTORS? FAMA-FRENCH 5 + MOMENTUM ON THE ACTIVE RETURNS")
    f = pd.read_parquet(bt.FRENCH)
    f.index = f.index.to_period("M")
    cols = {}
    for uni in UNIVERSES:
        for name in ("SUE alone", "SUE + return on capital", "P9 score (18 features)"):
            y = runs[(uni, "equal", name)]["net"] * 100
            both = pd.concat([y.rename("y"), f[bt.FACTORS]], axis=1).dropna()
            res = bt.hac_ols(both["y"], both[bt.FACTORS])
            col = {k: f"{res.loc[k, 'coef']:+.2f} ({res.loc[k, 'NW t']:+.1f})" for k in res.index}
            col["R2"] = f"{res.attrs['R2']:.2f}"
            cols[f"{uni}, {name}"] = col
    print("Equal-weighted versions: ACTIVE monthly return (Q5 minus benchmark, %, after\n"
          "costs) regressed on French's factors: coefficient (Newey-West t). alpha =\n"
          "the active return the known factors cannot explain.\n")
    print(pd.DataFrame(cols).to_string())
    if FACTOR_NOTES:
        print(f"\nWhat to notice:\n{FACTOR_NOTES}")


# ===========================================================================
# STEP 3 - HOW SURE?
# ===========================================================================
def how_sure(d: pd.DataFrame, full: pd.DataFrame, runs: dict[tuple, pd.DataFrame]) -> None:
    wf.banner("STEP 3 - HOW SURE? YEAR BY YEAR, REBALANCING, AND THE MULTIPLE-TESTING COUNT")
    rows = {}
    for uni in UNIVERSES:
        for name in ("SUE alone", "SUE + return on capital", "P9 score (18 features)"):
            act = runs[(uni, "equal", name)]["net"]
            by = act.groupby(act.index.year).mean()
            rows[f"{uni}, {name}"] = {str(y): v for y, v in by.items()}
    t = pd.DataFrame(rows).T
    print("Active net return by calendar year (equal-weighted, % a month):\n")
    print(t.to_string(float_format=lambda v: f"{v * 100:+.2f}"))
    s = scores(d)
    test = d["month"] >= wf.TEST_FROM
    rows = {}
    for uni, cut in UNIVERSES.items():
        for every, label in ((1, "monthly"), (3, "quarterly")):
            r = bt.long_only(d[test & (d["mcap"] >= cut)].assign(score=s["SUE alone"]), full, every, "equal")
            rows[(uni, label)] = {"active net": r["net"].mean(), "NW t": r["net"].mean() / wf.sf.newey_west_se(r["net"], 3),
                                  "turnover / year": r["turnover"].sum() / len(r) * 12}
    print("\nSUE alone, equal-weighted: monthly vs quarterly rebalancing:\n")
    print(pd.DataFrame(rows).T.to_string(formatters={"active net": lambda v: f"{v * 100:+.2f}",
                                                      "NW t": "{:+.1f}".format, "turnover / year": "{:.0%}".format}))
    ts = pd.Series({k: v["net"].mean() / wf.sf.newey_west_se(v["net"], 3) for k, v in runs.items()})
    print(f"\nOf the 20 portfolios: {(ts > 2).sum()} with active t > 2, {(ts > 3).sum()} with t > 3, "
          f"{(ts < -2).sum()} with t < -2.")
    print("  If none of the 20 had any edge, about 1 would pass t > 2 by luck (5% each,\n"
          "  fewer since they are correlated); t > 3 is the stricter bar (Harvey, Liu & Zhu).")
    if SURE_NOTES:
        print(f"\nWhat to notice:\n{SURE_NOTES}")


def main() -> None:
    d = ni.load()
    _, full = bt.load()
    runs = portfolios(d, full)
    known_factors(runs)
    how_sure(d, full, runs)
    pd.concat({" | ".join(k): v["net"] for k, v in runs.items()}, axis=1).to_parquet(
        ROOT / "data" / "p10" / "final_active.parquet")


if __name__ == "__main__":
    main()
