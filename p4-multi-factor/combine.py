"""
combine.py  (P4 - multi-factor combination)
===========================================
P2 and P3 tested factors ONE AT A TIME. A real stock-selection model gives
every stock ONE score built from several factors. Can a combination beat the
best single factor - and how much does machine learning help?

    python combine.py

    STEP 1  The core factors: how good alone, how alike
    STEP 2  The walk-forward frame, and the first combination: equal weights
    STEP 3  Learned weights: weight each factor by its PAST Rank IC
    STEP 4  Linear regression: weights fitted to past returns (OLS and Ridge)

NOT TESTED HERE: tree models (random forest, gradient boosting). Skipped on
purpose, after STEP 4. Each step that learned MORE from the data did WORSE
(equal +0.175 > IC weights +0.173 > Ridge +0.172 > OLS +0.165), and Ridge
chose to collapse into IC weighting. Trees learn far more again
(non-linearity, interactions), from 1-4 training years of a few thousand
rows each, on inputs already turned into ranks - so the expected result is
"no better, likely worse". Trees need more data: monthly data in Phase 2
(P8, LightGBM with walk-forward + purge/embargo) is where they get a fair
test. (On macOS, keep any tree library that bundles its own OpenMP out of
this process - see v3.)

Every factor is used as its WITHIN-SECTOR rank (P3), and every result is a
NEUTRAL Rank IC: returns ranked within sectors too. So all of P4 is about
picking stocks inside sectors, never about betting on sectors.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from factors import FACTORS, factor_scores
from neutral import by_year, sector_rank
from sklearn.linear_model import LinearRegression, Ridge
from stock_data import RETURN, SECTOR, YEAR, YEARS, load_panel

HERE = Path(__file__).resolve().parent
PLOTS = HERE / "plots"
RESULTS = HERE / "results"

# The core set P3 carried forward: one factor per story, all with the
# theory's direction confirmed within sectors. Return on capital and
# earnings yield are both "profit"; both are kept on purpose (see STEP 1).
CORE = ["Return on capital", "Earnings yield", "FCF margin", "Altman Z-score",
        "Share issuance", "Dividend yield"]

# Walk-forward (P1): to test report year Y, a method may learn only from
# report years BEFORE Y. 2014 is never tested - there is nothing before it.
TEST_YEARS = [2015, 2016, 2017, 2018]

# A company enters the universe only if at least this many core factors are
# known for it. A missing factor counts as 0.5 - the sector's middle - which
# says "no information": it neither helps nor hurts the company's score.
MIN_FACTORS = 3
MISSING = 0.5

# What to notice in each step, written AFTER running.
CORE_NOTES = (
    "  -> All six are right in 5 of 5 years within sectors, with mean ICs from\n"
    "     +0.079 (dividend yield) to +0.146 (return on capital).\n"
    "  -> They are only LOOSELY alike: average correlation +0.31. The one close\n"
    "     pair is return on capital and earnings yield (+0.61) - both measure\n"
    "     profit, one per dollar of capital, one per dollar of share price.\n"
    "     Dividend yield and Altman Z are the most different (+0.13).\n"
    "  -> Altman Z is missing for 91% of banks (it needs working capital and\n"
    "     sales, which banks do not report the usual way), so inside Financial\n"
    "     Services it mostly counts as 0.5 and the other five decide.\n"
    "  -> HONEST CAVEAT: these six were chosen in P2/P3 after seeing all five\n"
    "     years, test years included - a mild look-ahead in the CHOICE of\n"
    "     factors. It is softened because every one comes from research\n"
    "     published before 2014 (Basu 1977, Altman 1968, Pontiff & Woodgate\n"
    "     2008, ...), so an investor in 2014 could have picked the same set. But\n"
    "     we also LEFT OUT factors the literature liked that failed here\n"
    "     (book-to-market, size), and that choice did use the test years."
)
REG_NOTES = (
    "  -> Regression does not beat equal weights either. Best: Ridge on the core\n"
    "     six, +0.172 (equal weights +0.175). Plain OLS is worse (+0.165 core,\n"
    "     +0.151 all 39), and the gap is largest with ONE training year\n"
    "     (2015 -> 2016: +0.140 / +0.109 vs +0.163).\n"
    "  -> Ridge always picks the LARGEST alpha. Past ~100,000 its coefficients\n"
    "     are exactly proportional to X'y (corr +1.000) - each factor's own\n"
    "     covariance with the target, i.e. its pooled IC. Ridge with a huge\n"
    "     alpha IS IC weighting, and its ICs match STEP 3 (+0.172 vs +0.173 for\n"
    "     the core six, +0.164 vs +0.166 for all 39). The data's verdict:\n"
    "     accounting for correlations between factors does more harm than good\n"
    "     here. (The held-out ICs differ by only 0.004 across all alphas.)\n"
    "  -> WHY OLS hurts: it fits the small DIFFERENCES between near-copies, and\n"
    "     those differences are mostly noise. Look at OLS on all 39: leverage\n"
    "     -0.073 but debt-to-equity +0.063 (rank correlation +0.76 - they nearly\n"
    "     cancel); FCF margin +0.071 but FCF yield -0.043 (+0.75); EBITDA-to-EV\n"
    "     -0.078, the largest weight, AGAINST the theory. 17 of 39 coefficients\n"
    "     are negative. Ridge pulls these back: its top ten are the profit\n"
    "     measures and share issuance, as in STEP 3.\n"
    "  -> On the core six, OLS gives return on capital LESS weight (0.15) than\n"
    "     IC weighting (0.21), because earnings yield already carries much of\n"
    "     its information - that is the 'joint' fit at work. It just does not\n"
    "     help out of sample.\n"
    "  -> R2 and IC disagree. OLS has the higher out-of-sample R2 (2.90% vs\n"
    "     0.45%), Ridge the higher IC. A huge alpha shrinks every prediction\n"
    "     toward 0, which costs R2 (it scores the SIZE of the prediction) but\n"
    "     not IC (only the ORDER counts). For stock selection the order is what\n"
    "     we trade on. And note how small R2 is: explaining 3% of the return\n"
    "     ranks is already an IC of +0.17 - a strong stock-selection signal."
)
IC_NOTES = (
    "  -> Nothing beats plain equal weights (+0.175). As predicted - the '1/N\n"
    "     puzzle' (DeMiguel, Garlappi & Uppal 2009): with little data, the error\n"
    "     in ESTIMATED weights costs more than better weights could gain.\n"
    "  -> IC weights barely move away from equal (0.08 to 0.24 vs 0.17; the\n"
    "     scores correlate +0.99), because the six past ICs are similar.\n"
    "     Learning weights only pays when factors differ a lot in quality.\n"
    "  -> ICIR weights are the STEADIEST (ICIR +5.58) but lower on average\n"
    "     (+0.166): a std from 2-4 past ICs is itself very noisy.\n"
    "  -> Throwing in the whole zoo in the theory's direction HURTS (+0.121, and\n"
    "     +0.051 in 2016 -> 2017): 13 factors push the wrong way (size, sales\n"
    "     growth, ...) and many more are noise. More factors is not more breadth.\n"
    "  -> Letting the data set every weight AND direction from past ICs alone\n"
    "     gives +0.166 - close to the hand-picked six, with no hand-picking.\n"
    "     This is the honest number: no test-year information went into it. The\n"
    "     gap to equal weights (+0.009) is a rough price tag on the look-ahead\n"
    "     in choosing the core six - small. It wins in 2018 -> 2019 (+0.214),\n"
    "     when market cap's reversal was strongest (-0.275) and it was used\n"
    "     reversed; it loses in 2015 -> 2016, learning from one year only.\n"
    "  -> Top 6 by past |IC| is WORSE (+0.154) than the hand-picked six, although\n"
    "     each of its picks had a higher IC: it picks five or six PROFIT\n"
    "     measures every year - one story, six times. Choosing factors one by\n"
    "     one by their own IC ignores how alike they are. Breadth needs\n"
    "     DIFFERENT stories (STEP 2's formula).\n"
    "  -> Same reason in the all-39 weights: the eight largest are all profit\n"
    "     measures, and the core six get only 25% of the weight."
)
EQUAL_NOTES = (
    "  -> The simplest combination already wins: equal weight +0.175 vs the\n"
    "     best-so-far single factor +0.132, better in 4 of 4 test years. The\n"
    "     long-short spread rises from +15.7 to +20.3 points.\n"
    "  -> The formula predicts it almost exactly (+0.179 vs +0.175). Combining\n"
    "     helps because the factors are only loosely correlated: with an\n"
    "     average correlation of 0.31, six factors are worth about 1.5 times\n"
    "     one - not 6 times, and not the 2.45 times six independent ones would\n"
    "     give. This is 'breadth' from IR = IC x sqrt(breadth) again.\n"
    "  -> 'Best factor so far' shows the trap of chasing the past winner: in\n"
    "     2016 -> 2017 it picked FCF margin (best in 2014-2015), which then had\n"
    "     its worst year (+0.065). Equal weight never depends on one factor.\n"
    "  -> Its worst year is still better than the average single factor\n"
    "     (+0.122 in 2016 -> 2017), and it is the best method in 3 of 4 years.\n"
    "  -> Leave one out: dropping ANY factor makes it slightly worse (-0.002 to\n"
    "     -0.007), so each one adds something. Return on capital has the best\n"
    "     IC alone but removing it costs only -0.003: earnings yield covers\n"
    "     much of the same ground (correlation +0.61).\n"
    "  -> The top fifth improves the most: +6.8 vs +5.0 points above the\n"
    "     sector median (top gap +7.3). Combining helps find WINNERS, which\n"
    "     single factors were bad at (P2)."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def label(year: int) -> str:
    return f"{year} -> {year + 1}"


def summarize(ic: pd.DataFrame) -> pd.DataFrame:
    """Mean, ICIR and years right of a (method x year) table of ICs."""
    return pd.DataFrame({
        "mean IC": ic.mean(axis=1),
        "ICIR": ic.mean(axis=1) / ic.std(axis=1),
        "years > 0": (ic > 0).sum(axis=1).astype(str) + "/" + ic.notna().sum(axis=1).astype(str),
    })


# ===========================================================================
# BUILD - within-sector ranks of the core factors, one row per company-year
# ===========================================================================
def build(panel: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Within-sector ranks of EVERY zoo factor (missing -> 0.5), plus the target.

    The universe is set by the CORE factors only, so every method - core or
    whole zoo - is judged on exactly the same companies.
    """
    base = panel[["Ticker", YEAR, SECTOR, RETURN]].copy()
    base["profitable"] = panel["Net Income"] > 0

    ranks = sector_rank(factor_scores(panel, FACTORS), base)
    ranks = ranks.dropna(axis=1, how="all")   # industry momentum: no within-sector rank
    zoo = list(ranks.columns)
    base["n factors"] = ranks[CORE].notna().sum(axis=1)
    # The target every method tries to rank: the return's within-sector rank.
    base["target"] = sector_rank(base[RETURN], base)
    table = pd.concat([base, ranks[CORE].add_suffix(" (raw rank)"), ranks.fillna(MISSING)], axis=1)
    return table[(table["n factors"] >= MIN_FACTORS) & table["target"].notna()], zoo


# ===========================================================================
# STEP 1 - THE CORE FACTORS: HOW GOOD ALONE, HOW ALIKE
# ===========================================================================
def core_factors(table: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    banner(f"STEP 1 - THE {len(CORE)} CORE FACTORS: HOW GOOD ALONE, HOW ALIKE")
    years = table[YEAR]
    print(f"Universe: companies with at least {MIN_FACTORS} of the {len(CORE)} factors known "
          f"- {len(table) / years.nunique():.0f} a year.\n")

    known = table[[f"{c} (raw rank)" for c in CORE]].notna()
    known.columns = CORE
    banks = table[SECTOR] == "Financial Services"
    coverage = pd.DataFrame({"all companies": known.mean(), "Financial Services": known[banks].mean(),
                             "other sectors": known[~banks].mean()})
    print("Share of companies where each factor is known (otherwise it counts as 0.5):\n")
    print(coverage.to_string(float_format=lambda v: f"{v:.0%}"))

    ic = by_year(table[CORE], table["target"], years)
    print("\nNeutral Rank IC of each factor alone, every year:\n")
    print(ic.rename(columns=label).join(summarize(ic)).to_string(
        formatters={**{label(y): "{:+.3f}".format for y in YEARS},
                    "mean IC": "{:+.3f}".format, "ICIR": "{:+.2f}".format}))

    # How alike are they? Rank correlation between the factors, within each
    # year, then averaged. Only companies where BOTH are known - a filled-in
    # 0.5 would make factors look less alike than they are.
    raw = table[[f"{c} (raw rank)" for c in CORE]]
    raw.columns = CORE
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        corr = pd.DataFrame(np.nanmean(np.stack([
            g.corr(method="spearman").to_numpy() for _, g in raw.groupby(years)
        ]), axis=0), index=CORE, columns=CORE)
    print("\nRank correlation between the factors (within sectors, mean over years):\n")
    print(corr.to_string(float_format=lambda v: f"{v:+.2f}"))
    off = corr.to_numpy()[~np.eye(len(CORE), dtype=bool)]
    print(f"\n  average correlation between two different factors: {off.mean():+.2f}")
    if CORE_NOTES:
        print(f"\nWhat to notice:\n{CORE_NOTES}")
    return ic, corr


# ===========================================================================
# STEP 2 - THE WALK-FORWARD FRAME, AND THE FIRST COMBINATION: EQUAL WEIGHTS
# ===========================================================================
def equal_weight(table: pd.DataFrame, ic: pd.DataFrame, corr: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 2 - THE WALK-FORWARD FRAME, AND EQUAL WEIGHTS")
    print("Every method below is judged on the same four test years, using only\n"
          "the years before each one to learn anything:\n")
    for year in TEST_YEARS:
        train = [y for y in YEARS if y < year]
        print(f"  test {label(year)}   learn from report years {train[0]}-{train[-1]} "
              f"({len(train)} year{'s' if len(train) > 1 else ''})")

    years = table[YEAR]
    test = table[years.isin(TEST_YEARS)]

    # Equal weights: the average of the six within-sector ranks. Nothing is
    # learned from the data - which is why it is the honest first benchmark.
    composite = test[CORE].mean(axis=1)
    results = {"Equal weight (6)": by_year(composite.to_frame("c"), test["target"],
                                           test[YEAR]).loc["c"]}

    # The fair single-factor benchmark: in each test year, the factor with the
    # best mean IC in the PAST years. Picking the factor that turned out best
    # in the test years themselves would be look-ahead (P2's rule).
    picks, best_so_far = {}, {}
    for year in TEST_YEARS:
        past = ic.loc[:, [y for y in YEARS if y < year]].mean(axis=1)
        picks[year] = past.idxmax()
        best_so_far[year] = ic.loc[picks[year], year]
    results["Best factor so far"] = pd.Series(best_so_far)
    for name in CORE:
        results[name] = ic.loc[name, TEST_YEARS]

    table_ic = pd.DataFrame(results).T[TEST_YEARS]
    summary = table_ic.rename(columns=label).join(summarize(table_ic))
    print("\nNeutral Rank IC in the test years:\n")
    print(summary.to_string(formatters={**{label(y): "{:+.3f}".format for y in TEST_YEARS},
                                        "mean IC": "{:+.3f}".format, "ICIR": "{:+.2f}".format}))
    print("\n  'Best factor so far' each year: "
          + ", ".join(f"{label(y)} {picks[y]}" for y in TEST_YEARS))
    beats = (table_ic.loc["Equal weight (6)"] > table_ic.loc["Best factor so far"]).sum()
    print(f"  Equal weight beats the best-so-far single factor in {beats} of "
          f"{len(TEST_YEARS)} test years.")

    # Why combining helps: if k signals each have IC about IC_1 and their
    # average correlation is rho, the equal-weight average has an IC of about
    #     IC_1 x sqrt(k / (1 + (k - 1) x rho))
    # rho = 0 -> sqrt(k) times better; rho = 1 -> no better at all.
    k = len(CORE)
    rho = corr.to_numpy()[~np.eye(k, dtype=bool)].mean()
    single = table_ic.loc[CORE].mean(axis=1).mean()
    gain = np.sqrt(k / (1 + (k - 1) * rho))
    print(f"\nHow much SHOULD combining help? With k = {k} factors, average single IC\n"
          f"{single:+.3f} and average correlation {rho:+.2f}:\n"
          f"    predicted IC = {single:+.3f} x sqrt({k} / (1 + {k - 1} x {rho:.2f})) "
          f"= {single:+.3f} x {gain:.2f} = {single * gain:+.3f}\n"
          f"    actual IC    = {table_ic.loc['Equal weight (6)'].mean():+.3f}\n"
          f"  (With {k} UNcorrelated factors it would be x{np.sqrt(k):.2f}. The formula\n"
          "   assumes equal ICs and correlations, so treat it as a rough guide.)")

    # Leave one out: drop each factor in turn and recompute the equal weight.
    print("\nLeave one out - the equal-weight IC without each factor:\n")
    full = table_ic.loc["Equal weight (6)"].mean()
    for name in CORE:
        rest = [c for c in CORE if c != name]
        ic_without = by_year(test[rest].mean(axis=1).to_frame("c"), test["target"],
                             test[YEAR]).loc["c"].mean()
        print(f"    without {name:<18} {ic_without:+.3f}   ({ic_without - full:+.3f})")

    quintiles(test, composite, picks)
    if EQUAL_NOTES:
        print(f"\nWhat to notice:\n{EQUAL_NOTES}")

    plot_years(table_ic)
    RESULTS.mkdir(exist_ok=True)
    summary.to_csv(RESULTS / "equal_weight.csv", float_format="%.4f")
    return table_ic


def quintiles(test: pd.DataFrame, composite: pd.Series, picks: dict[int, str]) -> None:
    """Fifths within sectors (P3's method), test years only."""
    excess = test[RETURN] - test.groupby([YEAR, SECTOR])[RETURN].transform("median")
    best = pd.Series([test.at[i, picks[y]] for i, y in zip(test.index, test[YEAR])],
                     index=test.index)
    rows = {}
    for name, score in [("Equal weight (6)", composite), ("Best factor so far", best)]:
        fifth = np.ceil(sector_rank(score, test) * 5).clip(1, 5)
        medians = pd.DataFrame({"fifth": fifth, "excess": excess, YEAR: test[YEAR]}).dropna()
        per_year = medians.groupby([YEAR, "fifth"])["excess"].median().unstack()
        rows[name] = per_year.mean()
    q = pd.DataFrame(rows).T
    q.columns = [f"Q{int(c)}" for c in q.columns]
    q["Q5-Q1"] = q["Q5"] - q["Q1"]
    q["top gap"] = q["Q5"] - q["Q3"]
    print("\nFifths within sectors, test years: each fifth's median return minus its\n"
          "sector's median (percentage points):\n")
    print(q.to_string(float_format=lambda v: f"{v:+.1f}"))


def plot_years(table_ic: pd.DataFrame) -> None:
    PLOTS.mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(10, 4.5))
    names = list(table_ic.index)
    x = np.arange(len(TEST_YEARS))
    width = 0.8 / len(names)
    colours = ["#30638e", "#d1495b"] + ["#cccccc"] * (len(names) - 2)
    for i, name in enumerate(names):
        ax.bar(x + (i - len(names) / 2 + 0.5) * width, table_ic.loc[name], width,
               color=colours[i], label=name if i < 2 else None,
               edgecolor="white", linewidth=0.5)
    ax.bar([0], [0], color="#cccccc", label="each core factor alone")
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_xticks(x, [label(y) for y in TEST_YEARS])
    ax.set_ylabel("neutral Rank IC")
    ax.set_title("Equal-weight combination vs single factors, by test year")
    ax.legend(fontsize=8)
    fig.tight_layout()
    path = PLOTS / "equal_weight_by_year.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 3 - LEARNED WEIGHTS: WEIGHT EACH FACTOR BY ITS PAST RANK IC
# ===========================================================================
TOP_K = 6   # "let the data pick": the K zoo factors with the largest past |IC|


def combine(test: pd.DataFrame, weights: dict[int, pd.Series]) -> pd.Series:
    """Weighted average of within-sector ranks, with a different set of
    weights in each test year (each learned from that year's past only).

    Ranks are centred first (rank - 0.5), so a missing factor (0.5) adds
    exactly 0, and a NEGATIVE weight flips a factor's direction.
    """
    parts = []
    for year, w in weights.items():
        rows = test[test[YEAR] == year]
        parts.append((rows[w.index] - MISSING) @ w / w.abs().sum())
    return pd.concat(parts)


def ic_weighting(table: pd.DataFrame, zoo: list[str], equal: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - LEARNED WEIGHTS: WEIGHT EACH FACTOR BY ITS PAST RANK IC")
    years = table[YEAR]
    test = table[years.isin(TEST_YEARS)]
    # Every factor's neutral IC in every year. A method may only look at the
    # columns BEFORE its test year.
    zoo_ic = by_year(table[zoo], table["target"], years)

    def past(year: int) -> pd.DataFrame:
        return zoo_ic.loc[:, [y for y in YEARS if y < year]]

    methods: dict[str, dict[int, pd.Series]] = {
        # The benchmark from STEP 2, written as weights.
        "Equal weight (core 6)": {y: pd.Series(1.0, index=CORE) for y in TEST_YEARS},
        # More weight to the factors with the higher past IC. A factor whose
        # past IC is negative gets 0 - the core factors keep their theory sign.
        "IC-weighted (core 6)": {y: past(y).loc[CORE].mean(axis=1).clip(lower=0)
                                 for y in TEST_YEARS},
        # More weight to the STEADIER factors: mean / std of the past ICs. A
        # std needs 2+ years, so the first test year (1 past year) falls back
        # to IC weights.
        "ICIR-weighted (core 6)": {
            y: (past(y).loc[CORE].mean(axis=1) / past(y).loc[CORE].std(axis=1)).clip(lower=0)
            if past(y).shape[1] >= 2 else past(y).loc[CORE].mean(axis=1).clip(lower=0)
            for y in TEST_YEARS},
        # Throw in the whole zoo, each in the THEORY's direction, equal weights.
        f"Equal weight (all {len(zoo)}, theory sign)": {
            y: pd.Series(1.0, index=zoo) for y in TEST_YEARS},
        # Let the data decide everything: every zoo factor, weight = past mean
        # IC WITH its sign, so a factor that was reversed in the past is used
        # reversed. No hand-picking at all - and so no look-ahead in the choice.
        # A factor with no past IC at all (momentum and the F-score start in
        # 2015) gets weight 0 - one NaN weight would blank out every score.
        f"IC-weighted (all {len(zoo)}, learned sign)": {
            y: past(y).mean(axis=1).fillna(0) for y in TEST_YEARS},
        # Let the data pick K factors: the largest past |IC|, equal weights,
        # each in its past direction.
        f"Top {TOP_K} by past |IC| (learned sign)": {
            y: np.sign(past(y).mean(axis=1)).loc[
                past(y).mean(axis=1).abs().nlargest(TOP_K).index] for y in TEST_YEARS},
    }

    ic = pd.DataFrame({
        name: by_year(combine(test, w).to_frame("c"), test["target"], test[YEAR]).loc["c"]
        for name, w in methods.items()
    }).T[TEST_YEARS]
    ic.loc["Best factor so far"] = equal.loc["Best factor so far"]
    summary = ic.rename(columns=label).join(summarize(ic))
    # How different is each combination from plain equal weights? Rank
    # correlation of the two scores, within each test year, averaged.
    base = combine(test, methods["Equal weight (core 6)"])
    summary["corr w/ equal"] = [
        np.nan if name not in methods else
        by_year(combine(test, methods[name]).to_frame("c"), base, test[YEAR]).loc["c"].mean()
        for name in summary.index]
    print("Neutral Rank IC in the test years:\n")
    print(summary.to_string(formatters={**{label(y): "{:+.3f}".format for y in TEST_YEARS},
                                        "mean IC": "{:+.3f}".format, "ICIR": "{:+.2f}".format,
                                        "corr w/ equal": "{:+.2f}".format}, na_rep="-"))
    print("\n  corr w/ equal - rank correlation of the combined score with the\n"
          "                  equal-weight score (1.00 = same ranking)")

    weights = pd.DataFrame({label(y): w / w.sum()
                            for y, w in methods["IC-weighted (core 6)"].items()})
    print("\nThe learned IC weights of the core six, by test year (equal = 0.17):\n")
    print(weights.to_string(float_format=lambda v: f"{v:.2f}"))

    print(f"\nThe zoo factors the data picked (top {TOP_K} by past |IC|), by test year:\n")
    for year, w in methods[f"Top {TOP_K} by past |IC| (learned sign)"].items():
        picked = [f"{name}{' (-)' if sign < 0 else ''}" for name, sign in w.items()]
        print(f"  {label(year)}: {', '.join(picked)}")
    print("  (-) = used reversed, because its past IC was negative")

    learned = methods[f"IC-weighted (all {len(zoo)}, learned sign)"][TEST_YEARS[-1]]
    share = learned.abs() / learned.abs().sum()
    # Scores already point the theory's way (P2), so a negative learned weight
    # means "use this factor AGAINST the theory".
    flipped = [n for n in zoo if learned[n] < 0]
    print(f"\nIn the last test year, the all-{len(zoo)} IC weights put "
          f"{share.loc[CORE].sum():.0%} of the weight on the core six;\n"
          f"{len(flipped)} factors are used against the theory's direction: "
          f"{', '.join(flipped)}.")
    if IC_NOTES:
        print(f"\nWhat to notice:\n{IC_NOTES}")

    plot_methods(ic)
    summary.to_csv(RESULTS / "ic_weighting.csv", float_format="%.4f")
    return ic


def plot_methods(ic: pd.DataFrame) -> None:
    order = ic.mean(axis=1).sort_values().index
    fig, ax = plt.subplots(figsize=(11, 0.6 * len(order) + 1.5))
    y = np.arange(len(order))
    ax.barh(y, ic.loc[order].mean(axis=1), color="#cfdbe6", label="mean of the 4 test years")
    markers = ["o", "s", "^", "D"]
    for year, marker in zip(TEST_YEARS, markers):
        ax.scatter(ic.loc[order, year], y, marker=marker, color="#30638e", s=25,
                   label=label(year), zorder=3)
    ax.set_yticks(y, order, fontsize=9)
    ax.axvline(0, color="black", linewidth=0.8)
    ax.set_xlabel("neutral Rank IC")
    ax.set_title("Combination methods: each test year (markers) and the mean (bar)")
    ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1))
    fig.tight_layout()
    path = PLOTS / "methods.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 4 - LINEAR REGRESSION: WEIGHTS FITTED TO PAST RETURNS
# ===========================================================================
# Ridge's penalty: larger alpha = coefficients pulled harder toward 0. For
# scale: one year has ~4,000 companies, and a centred rank has variance 1/12,
# so one year's X'X diagonal is ~330; alpha ~ that size is a strong pull.
ALPHAS = [1, 10, 100, 1_000, 10_000, 100_000, 1_000_000, 10_000_000]
DEFAULT_ALPHA = 1_000   # used when there is only ONE training year to learn from


def fit_predict(model, train: pd.DataFrame, test: pd.DataFrame, cols: list[str]) -> pd.Series:
    """Fit on the training rows, score the test rows.

    X = centred within-sector ranks (rank - 0.5), y = centred return rank.
    The coefficients ARE the weights; regression sets them jointly, so two
    near-copies of one factor share a weight instead of counting twice.
    """
    model.fit(train[cols] - MISSING, train["target"] - 0.5)
    return pd.Series(model.predict(test[cols] - MISSING), index=test.index)


def choose_alpha(train: pd.DataFrame, cols: list[str]) -> tuple[float, str]:
    """Pick Ridge's alpha INSIDE the training years: leave one year out.

    Fit on all training years but one, measure the Rank IC on the one left
    out, average over the years, keep the best alpha. The test year is never
    touched. With one training year there is nothing to hold out.
    """
    years = sorted(train[YEAR].unique())
    if len(years) < 2:
        return DEFAULT_ALPHA, "default"
    score = {}
    for alpha in ALPHAS:
        ics = []
        for held in years:
            inner, out = train[train[YEAR] != held], train[train[YEAR] == held]
            pred = fit_predict(Ridge(alpha=alpha), inner, out, cols)
            ics.append(pred.corr(out["target"], method="spearman"))
        score[alpha] = np.mean(ics)
    best = max(score, key=score.get)
    return best, "chosen"


def regression(table: pd.DataFrame, zoo: list[str], learned: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 4 - LINEAR REGRESSION: WEIGHTS FITTED TO PAST RETURNS")
    feature_sets = {"core 6": CORE, f"all {len(zoo)}": zoo}
    preds: dict[str, list[pd.Series]] = {}
    coefs: dict[str, dict[int, pd.Series]] = {}
    alphas: dict[str, dict[int, str]] = {}

    for year in TEST_YEARS:
        train = table[table[YEAR] < year]
        test = table[table[YEAR] == year]
        for set_name, cols in feature_sets.items():
            ols = LinearRegression()
            name = f"OLS ({set_name})"
            preds.setdefault(name, []).append(fit_predict(ols, train, test, cols))
            coefs.setdefault(name, {})[year] = pd.Series(ols.coef_, index=cols)

            alpha, how = choose_alpha(train, cols)
            ridge = Ridge(alpha=alpha)
            name = f"Ridge ({set_name})"
            preds.setdefault(name, []).append(fit_predict(ridge, train, test, cols))
            coefs.setdefault(name, {})[year] = pd.Series(ridge.coef_, index=cols)
            alphas.setdefault(name, {})[year] = f"{alpha:,} ({how})"

    test = table[table[YEAR].isin(TEST_YEARS)]
    ic = pd.DataFrame({
        name: by_year(pd.concat(parts).to_frame("c"), test["target"], test[YEAR]).loc["c"]
        for name, parts in preds.items()
    }).T[TEST_YEARS]
    # Out-of-sample R^2 of the return RANK: how much of the ranking is explained.
    r2 = {}
    for name, parts in preds.items():
        p, y = pd.concat(parts), test["target"] - 0.5
        r2[name] = 1 - ((y - p) ** 2).sum() / (y ** 2).sum()
    for ref in ["Equal weight (core 6)", f"IC-weighted (all {len(zoo)}, learned sign)"]:
        ic.loc[ref] = learned.loc[ref]
    summary = ic.rename(columns=label).join(summarize(ic))
    summary["out-of-sample R2"] = pd.Series(r2)
    print("Neutral Rank IC in the test years (the last two rows are from STEPs 2-3):\n")
    print(summary.to_string(formatters={**{label(y): "{:+.3f}".format for y in TEST_YEARS},
                                        "mean IC": "{:+.3f}".format, "ICIR": "{:+.2f}".format,
                                        "out-of-sample R2": "{:+.2%}".format}, na_rep="-"))
    print("\n  out-of-sample R2 - share of the spread in test-year return RANKS that\n"
          "                     the prediction explains (0% = no better than 0.5)")

    print("\nRidge's alpha, chosen by leaving one TRAINING year out:\n")
    print(pd.DataFrame(alphas).rename(index=label).T.to_string())

    # Why does the LARGEST alpha keep winning? As alpha grows, Ridge's
    # coefficients turn proportional to X'y - each factor's own covariance
    # with the target, i.e. (with centred ranks) its pooled IC. Ridge with a
    # huge alpha IS IC weighting: it stops accounting for correlations.
    last = TEST_YEARS[-1]
    train = table[table[YEAR] < last]
    cols = zoo
    xy = (train[cols] - MISSING).mul(train["target"] - 0.5, axis=0).sum()
    print(f"\nLast test year, all {len(zoo)} factors - leave-one-training-year-out IC for\n"
          "each alpha, and how close Ridge's coefficients are to X'y:\n")
    for alpha in ALPHAS:
        ics = []
        for held in sorted(train[YEAR].unique()):
            inner, out = train[train[YEAR] != held], train[train[YEAR] == held]
            pred = fit_predict(Ridge(alpha=alpha), inner, out, cols)
            ics.append(pred.corr(out["target"], method="spearman"))
        coef = Ridge(alpha=alpha).fit(train[cols] - MISSING, train["target"] - 0.5).coef_
        print(f"    alpha {alpha:>12,}   held-out IC {np.mean(ics):+.4f}   "
              f"corr(coef, X'y) {np.corrcoef(coef, xy)[0, 1]:+.3f}")

    print("\nWeights of the core six, last test year - share of total |weight|\n"
          "(OLS vs IC weights from STEP 3; equal = 0.17):\n")
    past_ic = by_year(table[CORE], table["target"], table[YEAR]).loc[:, [y for y in YEARS if y < last]]
    w = pd.DataFrame({
        "OLS": coefs["OLS (core 6)"][last],
        "Ridge": coefs["Ridge (core 6)"][last],
        "IC weights": past_ic.mean(axis=1).clip(lower=0),
    })
    print((w / w.abs().sum()).to_string(float_format=lambda v: f"{v:+.2f}"))

    big = f"all {len(zoo)}"
    print(f"\nThe {big} models, last test year - the 10 largest coefficients\n"
          "(share of total |weight|; '-' = used against the theory's direction):\n")
    for name in [f"OLS ({big})", f"Ridge ({big})"]:
        c = coefs[name][last]
        share = c / c.abs().sum()
        top = share.abs().nlargest(10).index
        print(f"  {name}:")
        for factor in top:
            print(f"      {factor:<26} {share[factor]:+.3f}")
        print(f"      ... {int((c < 0).sum())} of {len(c)} coefficients negative")
    if REG_NOTES:
        print(f"\nWhat to notice:\n{REG_NOTES}")

    summary.to_csv(RESULTS / "regression.csv", float_format="%.4f")
    return ic


def main() -> None:
    table, zoo = build(load_panel())
    ic, corr = core_factors(table)
    equal = equal_weight(table, ic, corr)
    learned = ic_weighting(table, zoo, equal)
    regression(table, zoo, learned)


if __name__ == "__main__":
    main()
