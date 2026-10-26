"""
backtest.py  (P5 - from a score to a portfolio)
===============================================
P2-P4 measured the RANKING (Rank IC). An investor holds a PORTFOLIO and
earns its return. This step turns P4's score into portfolios and asks what
they would have earned - first on paper, then with real-world frictions.

    python backtest.py

    STEP 1  Clean the returns: a portfolio return is a MEAN, and means break
    STEP 2  Five portfolios by score, every year, against the market
    STEP 3  Long-short: buy the best fifth, short the worst - who earns it?
    STEP 4  Closer to reality: turnover, trading costs, small stocks, size weights
    STEP 5  What five yearly returns cannot tell us

The signal is P4's winner: the equal-weight average of the six core factors'
within-sector ranks. It learns nothing from the data, so all five report
years (2014-2018) can be tested - no training years are used up.

Each year: at the report, sort every sector's companies into fifths by the
score, buy each fifth with EQUAL weights, hold for the next year, repeat.
Fifths are cut within each sector, so every portfolio has the market's
sector mix - the results are stock selection, not sector bets (P3).
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats as sps
from factors import FACTORS, factor_scores
from neutral import sector_rank
from stock_data import RETURN, SECTOR, YEAR, YEARS, load_panel

HERE = Path(__file__).resolve().parent
PLOTS = HERE / "plots"
RESULTS = HERE / "results"

# P4's signal.
CORE = [
    "Return on capital",
    "Earnings yield",
    "FCF margin",
    "Altman Z-score",
    "Share issuance",
    "Dividend yield",
]
MIN_FACTORS = 3
MISSING = 0.5

# Return cleaning (see STEP 1). A next-year return above CAP is counted as
# CAP; a price cannot fall more than 100%.
CAP = 1_000
FLOOR = -100

# Market caps above this are data errors: no US-listed company was worth more
# than ~$1.1 trillion before 2019, yet IGLD (a small Israeli telecom) shows
# $96 trillion and SBT $1.4 trillion. Found in STEP 4, when size weights put
# 78% of the "market" in IGLD. Such values are treated as missing.
MAX_MARKET_CAP = 1.2e12

# S&P 500 PRICE return during each year after the report (no dividends - our
# stock returns are price changes too). From P0.
SP500 = {2014: -0.7, 2015: +9.5, 2016: +19.4, 2017: -6.2, 2018: +28.9}

# What to notice in each step, written AFTER running.
CLEAN_NOTES = (
    "  -> One row decides a whole year if left alone: GNL's +2,418,601% lifts the\n"
    "     2014 -> 2015 universe mean from +0.0% to +1,017%. Medians never noticed.\n"
    "  -> Not every big number is an error. TNDM (+1,395%, 2018) and AXSM\n"
    "     (+3,757%, 2019) really rose that much; INVH, PEN, AKCA went public that\n"
    "     year, so there was no start-of-year price and the 'return' is fake.\n"
    "     No threshold separates the two, so DROPPING big returns would also\n"
    "     delete real winners. CAPPING keeps a real winner as a big winner\n"
    "     (+1,000%) and stops an error from swamping the mean.\n"
    "  -> The wild rows are not spread evenly: 13 of the 37 sit in fifth 1 (the\n"
    "     worst score), only 4 in fifth 5. So the treatment is not neutral -\n"
    "     see the sensitivity table in STEP 2."
)
LIMIT_NOTES = (
    "  -> (a) Five numbers prove little. The long-short's ratio of +1.23 could\n"
    "     be anything from +0.07 to +2.40; its mean passes a t-test only at the\n"
    "     edge (p = 0.051). The long leg and long-only results cannot be told\n"
    "     apart from 0 at the usual 95% level.\n"
    "  -> A CORRECTION to what I said before piece 1: more FREQUENT data does\n"
    "     not fix this. Judging a Sharpe ratio needs YEARS: a true Sharpe of\n"
    "     0.5 needs ~17 years of yearly data and still ~15 years of monthly\n"
    "     data. What monthly data does give: 12 test periods a year for the\n"
    "     ranking (IC), correct timing, and price factors. What judges a\n"
    "     strategy is a LONG history - FMP's 30+ years matter more than its\n"
    "     monthly frequency.\n"
    "  -> (b) The timing problem is real and one-sided: the first 2-3 months of\n"
    "     every holding year are earned with reports not yet public, and that\n"
    "     includes the earnings-announcement price moves, which most likely go\n"
    "     in the signal's favour (the same profit news our factors are built on).\n"
    "     So every return in P5 is somewhat INFLATED, by an amount we cannot\n"
    "     measure here.\n"
    "  -> (c) Survivorship: no row lacks a next-year return, and only 0.4-0.6%\n"
    "     of companies are missing from the next year's file - far below the\n"
    "     several percent of US-listed companies that delist in a normal year\n"
    "     (mergers, bankruptcies, failing listing rules). And the cleaned\n"
    "     universe GROWS each year (3,616 -> 4,138). Both fit a dataset built\n"
    "     AFTER the fact from companies that still existed. The missing\n"
    "     companies are most likely the failures - loss-makers, our Q1. If\n"
    "     so, Q1's true return was WORSE than measured (the short leg is\n"
    "     understated), while the universe and Q5 look better than they were.\n"
    "  -> Bottom line for Phase 1: the ranking is real (P2-P4), the paper\n"
    "     profit is mostly in micro-caps and the short side (P5), and the exact\n"
    "     size of any number here is uncertain. Phase 2 (P6) rebuilds the data\n"
    "     with filing dates, delisted companies and a much longer history."
)
REAL_NOTES = (
    "  -> (a) Trading costs barely matter: rebalancing once a year replaces about\n"
    "     40% of Q5 (about 50% of Q1). Even the size-based costs cost Q5 only\n"
    "     0.4 points a year (+13.2 -> +12.8) and long-short 1.4 (+9.7 -> +8.3).\n"
    "  -> SHORTING costs matter much more: a 2% yearly borrow fee takes\n"
    "     long-short to +6.3, 5% to +3.3 - and Q1's small, speculative stocks\n"
    "     are exactly the ones that are expensive (or impossible) to borrow.\n"
    "  -> (b) The big surprise: most of the profit lives in MICRO-CAPS. Without\n"
    "     companies under $300M, long-short falls from +9.7 to +3.1; above $1B\n"
    "     it is GONE (-1.1, right in 2 of 5 years). 61% of Q1 are micro-caps.\n"
    "     Checked with ranks: the score's neutral IC is +0.198 among micro-caps,\n"
    "     +0.090 at $0.3-1B and +0.076 above $1B. The ranking still works among\n"
    "     large companies (median stock: Q1 +4.4 ... Q5 +10.7), but too weakly\n"
    "     to survive in MEAN returns.\n"
    "  -> Why this matters: micro-caps are where costs, borrow fees and\n"
    "     capacity limits bite hardest - a fund cannot put much money into an\n"
    "     $80M company. A strategy that only works there is largely a PAPER\n"
    "     profit for anyone but a very small investor.\n"
    "  -> (c) Weighted by size, the long side earns nothing: Q5 - universe +0.2\n"
    "     (2 of 5 years). Long-short keeps +4.0, mostly from the 2017 -> 2018\n"
    "     crash (+13.4). Q5 beating the S&P 500 (+2.3) is not skill: the size-\n"
    "     weighted universe beats it too (+2.1), because it is a different set\n"
    "     of stocks (it includes foreign ADRs, for one).\n"
    "  -> Data lesson, again: size weights exposed a $96 TRILLION market cap\n"
    "     (IGLD) that equal weights had hidden. Every new way of using a column\n"
    "     can expose new errors in it."
)
LS_NOTES = (
    "  -> The SHORT leg earns more than the long leg: +6.3 vs +3.4 points a year\n"
    "     (65% of the +9.7). As P2-P3 found with medians, the signal is best at\n"
    "     spotting LOSERS.\n"
    "  -> Long-short is much calmer than owning stocks: std 7.9 vs the\n"
    "     universe's 16.2, and its best year relative to the market was the\n"
    "     crash: 2017 -> 2018, universe -14.2, long-short +15.0. When the market\n"
    "     falls, weak companies fall hardest. Its only losing year is small\n"
    "     (-1.1, 2016 -> 2017, the lottery year of STEP 2).\n"
    "  -> But the short leg rests on a few names. The 10 best stocks of Q1 -\n"
    "     about 1% of it - add +7.6 points to Q1's mean on average (+11.9 in\n"
    "     2014 -> 2015): MORE than the whole short leg earns (+6.3). A short\n"
    "     seller wins on hundreds of small losers and gives much of it back on\n"
    "     ten jackpots. And returns are capped at 1,000% here: real jackpots\n"
    "     (TNDM +1,395%) hurt even more. In Q5 the top 10 add only +2.7.\n"
    "  -> Not counted yet: shorting costs. Borrowing shares of small,\n"
    "     heavily shorted companies can cost several % a year or far more, and\n"
    "     some cannot be borrowed at all - exactly the Q1 kind of stock.\n"
    "  -> A practical middle way: keep the long leg and hedge the market with\n"
    "     a cheap index short instead of 800 single-stock shorts. That is the\n"
    "     'long leg' row: +3.4 a year, std only 3.3, no lottery tickets. (Our\n"
    "     'universe' is an equal-weighted, small-cap-heavy index; a real hedge\n"
    "     such as Russell 2000 futures would track it only roughly.)"
)
PORTFOLIO_NOTES = (
    "  -> The best fifth beats the equal-weighted market by +3.4 points a year\n"
    "     on average, in 4 of 5 years: $1 grows to $1.78 vs $1.52. The average\n"
    "     fifths form a clean staircase: +3.5, +9.7, +10.3, +12.1, +13.2.\n"
    "  -> Against the S&P 500 it is closer: +3.0 a year, but only 3 of 5 years.\n"
    "     2018 -> 2019 was a big-company year (S&P +28.9 vs the equal-weighted\n"
    "     universe +20.4): our portfolios hold ~800 mostly small stocks with\n"
    "     equal weights, so the S&P is not their natural benchmark.\n"
    "  -> Q1's MEAN (+3.5) is far above its MEDIAN stock (-8.2). The worst fifth\n"
    "     is full of lottery tickets: 6.1% of its stocks more than doubled (Q5:\n"
    "     1.9%). Most of them lose, a few win enormously.\n"
    "  -> That is why 2016 -> 2017 failed in MEAN terms (Q5 - Q1 -1.1) although\n"
    "     the ranking worked (P4's IC that year +0.122; median stock Q1 +3.2 vs\n"
    "     Q5 +17.8): a handful of Q1 jackpots pulled its average up. A Rank IC\n"
    "     and a portfolio return can disagree when returns are this skewed.\n"
    "  -> The mean spread (+9.7) is about half of P4's median spread (+20.3)\n"
    "     for the same reason - and it is a warning for SHORTING Q1 (piece 2):\n"
    "     the short side holds the jackpots.\n"
    "  -> Sensitivity: the cap at 1,000% is the MOST conservative choice (+3.4).\n"
    "     Capping at 500% or dropping big rows gives +4.1 to +4.3, because it\n"
    "     removes more of Q1's jackpots. With no cleaning, the numbers are\n"
    "     meaningless (Q5 - universe -140 points)."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def label(year: int) -> str:
    return f"{year} -> {year + 1}"


def build(panel: pd.DataFrame) -> pd.DataFrame:
    """One row per company-year: the P4 score, its within-sector fifth, returns."""
    table = panel[["Ticker", YEAR, SECTOR, RETURN, "Market Cap"]].copy()
    table["profitable"] = panel["Net Income"] > 0
    cap = table["Market Cap"]
    table["Market Cap"] = cap.where((cap > 0) & (cap <= MAX_MARKET_CAP))
    ranks = sector_rank(
        factor_scores(panel, [f for f in FACTORS if f.name in CORE])[CORE], table
    )
    table["n factors"] = ranks.notna().sum(axis=1)
    table["score"] = (ranks.fillna(MISSING) - MISSING).mean(axis=1)
    table = table[(table["n factors"] >= MIN_FACTORS) & table[RETURN].notna()].copy()
    # Fifth 1 = lowest score ... 5 = highest, within each (year, sector).
    table["fifth"] = np.ceil(sector_rank(table["score"], table) * 5).clip(1, 5)
    table["return"] = table[RETURN].clip(FLOOR, CAP)
    return table[table["fifth"].notna()]


# ===========================================================================
# STEP 1 - CLEAN THE RETURNS: A PORTFOLIO RETURN IS A MEAN, AND MEANS BREAK
# ===========================================================================
def clean_returns(table: pd.DataFrame) -> dict[str, pd.Series]:
    banner("STEP 1 - CLEAN THE RETURNS: A PORTFOLIO RETURN IS A MEAN")
    raw = table[RETURN]
    print(
        "Until now we used MEDIANS and RANKS, which a few wild values cannot\n"
        "move. A portfolio's return is the MEAN of its stocks' returns.\n"
    )
    print("Next-year returns above each threshold (universe, all 5 years):\n")
    for t in [300, 1_000, 10_000]:
        print(f"    above {t:>6,}%: {(raw > t).sum():>3} rows")
    print(f"    below   -100%: {(raw < -100).sum():>3} row(s) - impossible for a price")

    wild = table.loc[raw > CAP, ["Ticker", YEAR, SECTOR, RETURN, "fifth"]]
    print(f"\nThe {len(wild)} rows above {CAP:,}% (fifth 5 = best score):\n")
    print(
        wild.sort_values(RETURN, ascending=False).to_string(
            index=False,
            formatters={RETURN: "{:,.0f}%".format, "fifth": "{:.0f}".format},
        )
    )

    # Four ways to treat them. Main result = cap; the rest show sensitivity.
    treatments = {
        f"cap at {CAP:,}% (main)": raw.clip(FLOOR, CAP),
        "cap at 500%": raw.clip(FLOOR, 500),
        f"drop rows > {CAP:,}%": raw.clip(lower=FLOOR).where(raw <= CAP),
        "no cleaning": raw,
    }
    means = pd.DataFrame(
        {name: r.groupby(table[YEAR]).mean() for name, r in treatments.items()}
    )
    means["median (P2-P4)"] = raw.groupby(table[YEAR]).median()
    print("\nEqual-weighted MEAN return of the whole universe, by year (%):\n")
    print(means.rename(index=label).to_string(float_format=lambda v: f"{v:+,.1f}"))
    if CLEAN_NOTES:
        print(f"\nWhat to notice:\n{CLEAN_NOTES}")
    return treatments


# ===========================================================================
# STEP 2 - FIVE PORTFOLIOS BY SCORE, EVERY YEAR, AGAINST THE MARKET
# ===========================================================================
def portfolios(table: pd.DataFrame, treatments: dict[str, pd.Series]) -> pd.DataFrame:
    banner("STEP 2 - FIVE PORTFOLIOS BY SCORE, EVERY YEAR, AGAINST THE MARKET")
    years = table[YEAR]
    yearly = table.groupby([YEAR, "fifth"])["return"].mean().unstack()
    yearly.columns = [f"Q{int(c)}" for c in yearly.columns]
    yearly["universe"] = table.groupby(YEAR)["return"].mean()
    yearly["S&P 500"] = pd.Series(SP500)
    yearly["Q5 - universe"] = yearly["Q5"] - yearly["universe"]
    yearly["Q5 - S&P 500"] = yearly["Q5"] - yearly["S&P 500"]
    yearly["Q5 - Q1"] = yearly["Q5"] - yearly["Q1"]
    n = table.groupby([YEAR, "fifth"]).size().unstack()

    print(
        "Equal-weighted MEAN return of each fifth, held for the year after the\n"
        f"report (%; returns capped at {CAP:,}%). Q5 = highest score.\n"
    )
    show = yearly.rename(index=label)
    show.loc["average"] = yearly.mean()
    print(show.to_string(float_format=lambda v: f"{v:+.1f}"))
    print(
        "\n  years > 0: "
        + ", ".join(
            f"{c} {int(v)}/{len(yearly)}" for c, v in (yearly > 0).sum().items()
        )
    )
    print(f"\n  stocks per fifth per year: {n.min().min():.0f} to {n.max().max():.0f}")

    # Growth of $1 - compounding the five yearly returns.
    growth = (
        1 + yearly[["Q1", "Q2", "Q3", "Q4", "Q5", "universe", "S&P 500"]] / 100
    ).prod()
    print("\nGrowth of $1 over the 5 years (2015-2019):\n")
    print("    " + "   ".join(f"{k} ${v:.2f}" for k, v in growth.items()))

    # Median stock inside each fifth: the TYPICAL holding, not the average.
    fifths = ["Q1", "Q2", "Q3", "Q4", "Q5"]
    med = table.groupby([YEAR, "fifth"])[RETURN].median().unstack().mean()
    typical = pd.DataFrame(
        [yearly[fifths].mean().to_numpy(), med.to_numpy()],
        index=["mean (portfolio)", "median stock"],
        columns=fifths,
    )
    print("\nMean vs median stock in each fifth (average over years, %):\n")
    print(typical.to_string(float_format=lambda v: f"{v:+.1f}"))

    # Does the conclusion depend on how the bad data was treated?
    rows = {}
    for name, r in treatments.items():
        by = r.groupby([years, table["fifth"]]).mean().unstack()
        universe = r.groupby(years).mean()
        rows[name] = {
            "Q5 - universe": (by[5] - universe).mean(),
            "Q5 - Q1": (by[5] - by[1]).mean(),
            "Q1 - universe": (by[1] - universe).mean(),
        }
    print("\nSensitivity - average yearly spreads (pp) under each cleaning choice:\n")
    print(pd.DataFrame(rows).T.to_string(float_format=lambda v: f"{v:+,.1f}"))
    if PORTFOLIO_NOTES:
        print(f"\nWhat to notice:\n{PORTFOLIO_NOTES}")

    plot_growth(yearly)
    RESULTS.mkdir(exist_ok=True)
    yearly.rename(index=label).to_csv(
        RESULTS / "fifths_by_year.csv", float_format="%.2f"
    )
    return yearly


def plot_growth(yearly: pd.DataFrame) -> None:
    PLOTS.mkdir(exist_ok=True)
    cols = ["Q1", "Q2", "Q3", "Q4", "Q5", "universe", "S&P 500"]
    path_values = pd.concat(
        [
            pd.DataFrame([[1.0] * len(cols)], columns=cols, index=[YEARS[0]]),
            (1 + yearly[cols] / 100).cumprod().set_index(yearly.index + 1),
        ]
    )
    fig, ax = plt.subplots(figsize=(9, 5))
    colours = {
        "Q1": "#d1495b",
        "Q2": "#edae49",
        "Q3": "#bbbbbb",
        "Q4": "#66a182",
        "Q5": "#00798c",
        "universe": "black",
        "S&P 500": "#8d6a9f",
    }
    for c in cols:
        ax.plot(
            path_values.index,
            path_values[c],
            marker="o",
            color=colours[c],
            label=c,
            linewidth=2.5 if c in ("Q5", "Q1") else 1.5,
            linestyle="--" if c in ("universe", "S&P 500") else "-",
        )
    ax.set_xticks(
        path_values.index,
        [f"start {y + 1}" if y == YEARS[0] else f"end {y}" for y in path_values.index],
    )
    ax.set_ylabel("value of $1")
    ax.set_title("Growth of $1: fifths by score (within sectors, equal-weighted)")
    ax.legend(fontsize=8)
    fig.tight_layout()
    path = PLOTS / "growth_by_fifth.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 3 - LONG-SHORT: BUY THE BEST FIFTH, SHORT THE WORST - WHO EARNS IT?
# ===========================================================================
JACKPOTS = 10   # "lottery tickets": the best-performing stocks in a fifth


def stats(r: pd.Series) -> dict[str, float]:
    """Yearly returns (%) -> the usual summary. With 5 points, read loosely."""
    return {"mean": r.mean(), "std": r.std(), "mean / std": r.mean() / r.std(),
            "worst year": r.min(), "years > 0": (r > 0).sum()}


def long_short(table: pd.DataFrame, yearly: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - LONG-SHORT: BUY THE BEST FIFTH, SHORT THE WORST")
    print("Long-short = $1 in the best fifth (Q5) + $1 SHORT in the worst (Q1).\n"
          "Shorting = borrowing shares and selling them; you gain when they fall.\n"
          "The market's move cancels out, roughly: what is left is selection.\n"
          "It splits into two legs, each measured against the universe:\n"
          "    Q5 - Q1 = (Q5 - universe)  +  (universe - Q1)\n"
          "              long leg            short leg\n")
    legs = pd.DataFrame({
        "universe": yearly["universe"],
        "long leg (Q5 - univ.)": yearly["Q5"] - yearly["universe"],
        "short leg (univ. - Q1)": yearly["universe"] - yearly["Q1"],
        "long-short (Q5 - Q1)": yearly["Q5 - Q1"],
    })
    show = legs.rename(index=label)
    show.loc["average"] = legs.mean()
    print(show.to_string(float_format=lambda v: f"{v:+.1f}"))

    summary = pd.DataFrame({name: stats(legs[name]) for name in legs.columns[1:]}).T
    summary.loc["long only, Q5"] = stats(yearly["Q5"])
    summary.loc["universe"] = stats(yearly["universe"])
    print("\nRisk and return over the 5 years (yearly returns, %):\n")
    print(summary.to_string(formatters={
        "mean": "{:+.1f}".format, "std": "{:.1f}".format, "mean / std": "{:+.2f}".format,
        "worst year": "{:+.1f}".format, "years > 0": "{:.0f}/5".format}))
    print("\n  mean / std of YEARLY returns is a rough Sharpe-like ratio (no risk-free\n"
          "  rate). From 5 numbers it is very imprecise - see piece 4.")

    # The lottery tickets: how much of each fifth's mean comes from its few
    # best stocks? For a SHORT seller, those are the positions that hurt.
    rows = {}
    for (year, fifth), g in table[table["fifth"].isin([1, 5])].groupby([YEAR, "fifth"]):
        top = g["return"].nlargest(JACKPOTS)
        rows[(year, int(fifth))] = {
            "stocks": len(g),
            "mean": g["return"].mean(),
            f"mean without top {JACKPOTS}": g["return"].drop(top.index).mean(),
            f"top {JACKPOTS} add": g["return"].mean() - g["return"].drop(top.index).mean(),
            "best stock": top.iloc[0],
        }
    jack = pd.DataFrame(rows).T
    jack.index = [f"{label(y)}  Q{q}" for y, q in jack.index]
    print(f"\nLottery tickets - how much do the {JACKPOTS} best stocks of a fifth (about\n"
          "1% of its ~800 stocks) add to the fifth's mean return? (%)\n")
    print(jack.to_string(formatters={
        "stocks": "{:.0f}".format, "mean": "{:+.1f}".format,
        f"mean without top {JACKPOTS}": "{:+.1f}".format,
        f"top {JACKPOTS} add": "{:+.1f}".format, "best stock": "{:+,.0f}".format}))
    q1 = jack[jack.index.str.endswith("Q1")][f"top {JACKPOTS} add"]
    q5 = jack[jack.index.str.endswith("Q5")][f"top {JACKPOTS} add"]
    print(f"\n  average: the top {JACKPOTS} add {q1.mean():+.1f} points to Q1, "
          f"{q5.mean():+.1f} to Q5.")
    if LS_NOTES:
        print(f"\nWhat to notice:\n{LS_NOTES}")

    plot_legs(legs)
    legs.rename(index=label).to_csv(RESULTS / "long_short.csv", float_format="%.2f")
    return legs


def plot_legs(legs: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(9, 4.5))
    x = np.arange(len(legs))
    ax.bar(x - 0.2, legs["long leg (Q5 - univ.)"], 0.4, color="#00798c", label="long leg: Q5 - universe")
    ax.bar(x + 0.2, legs["short leg (univ. - Q1)"], 0.4, color="#d1495b",
           label="short leg: universe - Q1")
    ax.plot(x, legs["long-short (Q5 - Q1)"], "ko-", label="long-short total: Q5 - Q1")
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_xticks(x, [label(y) for y in legs.index])
    ax.set_ylabel("percentage points")
    ax.set_title("Where the long-short return comes from, by year")
    ax.legend(fontsize=8)
    fig.tight_layout()
    path = PLOTS / "long_short_legs.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 4 - CLOSER TO REALITY: TURNOVER, COSTS, SMALL STOCKS, SIZE WEIGHTS
# ===========================================================================
# Cost of ONE trade (buy or sell), as a share of the amount traded: half the
# bid-ask spread plus price impact. Assumed round numbers, by company size -
# small companies are far more expensive to trade.
SIZE_COST = [(10e9, 0.0005), (2e9, 0.0015), (300e6, 0.0040), (0, 0.0150)]  # (min cap, cost)
FLAT_COSTS = [0.0010, 0.0030, 0.0050]
BORROW_FEES = [0.02, 0.05]   # yearly cost of borrowing the shorted stocks
CAP_LIMITS = [300e6, 1e9, 2e9]


def size_cost(market_cap: pd.Series) -> pd.Series:
    cost = pd.Series(SIZE_COST[-1][1], index=market_cap.index)
    for floor, c in reversed(SIZE_COST[:-1]):
        cost[market_cap >= floor] = c
    return cost


def trades(table: pd.DataFrame, fifth: int) -> dict[int, pd.DataFrame]:
    """Each year's trades for one fifth, equal-weighted, rebalanced yearly.

    Before trading, last year's weights have DRIFTED with last year's returns
    (winners grew, losers shrank). |new weight - drifted weight| is what must
    be bought or sold - for stocks that stay, too, to restore equal weights.
    """
    out, previous = {}, None
    for year in YEARS:
        g = table[(table[YEAR] == year) & (table["fifth"] == fifth)].drop_duplicates("Ticker")
        new = pd.Series(1 / len(g), index=g["Ticker"].to_numpy())
        if previous is None:
            drifted = pd.Series(dtype=float)
        else:
            grown = previous["weight"] * (1 + previous["return"] / 100)
            drifted = grown / grown.sum()
        change = new.sub(drifted, fill_value=0).abs()
        caps = pd.concat([g.set_index("Ticker")["Market Cap"],
                          previous["cap"] if previous is not None else pd.Series(dtype=float)])
        caps = caps[~caps.index.duplicated()].reindex(change.index)
        out[year] = pd.DataFrame({"traded": change, "cost": size_cost(caps.fillna(0))})
        previous = pd.DataFrame({"weight": new, "return": g.set_index("Ticker")["return"],
                                 "cap": g.set_index("Ticker")["Market Cap"]})
    return out


def reranked(table: pd.DataFrame) -> pd.DataFrame:
    """Re-cut the fifths inside a smaller universe (e.g. without micro-caps)."""
    table = table.copy()
    table["fifth"] = np.ceil(sector_rank(table["score"], table) * 5).clip(1, 5)
    return table[table["fifth"].notna()]


def spreads(table: pd.DataFrame) -> dict[str, float]:
    by = table.groupby([YEAR, "fifth"])["return"].mean().unstack()
    universe = table.groupby(YEAR)["return"].mean()
    ls = by[5] - by[1]
    return {"stocks/yr": len(table) / table[YEAR].nunique(),
            "Q5": by[5].mean(), "universe": universe.mean(),
            "long leg": (by[5] - universe).mean(), "short leg": (universe - by[1]).mean(),
            "long-short": ls.mean(), "LS years > 0": (ls > 0).sum()}


def cap_weighted(table: pd.DataFrame) -> pd.DataFrame:
    """Size-weighted returns, kept sector-neutral.

    Inside each sector, a fifth's return is weighted by market cap; the
    sectors are then combined with the UNIVERSE's size weights, so every
    portfolio still has the same sector mix as the size-weighted market.
    """
    d = table[table["Market Cap"].notna()]
    rows = {}
    for year, g in d.groupby(YEAR):
        sector_w = g.groupby(SECTOR)["Market Cap"].sum() / g["Market Cap"].sum()
        row = {}
        for name, part in [("Q1", g[g["fifth"] == 1]), ("Q5", g[g["fifth"] == 5]), ("universe", g)]:
            r = part.groupby(SECTOR).apply(
                lambda s: np.average(s["return"], weights=s["Market Cap"]), include_groups=False)
            row[name] = (r * sector_w).sum() / sector_w[r.index].sum()
        rows[year] = row
    out = pd.DataFrame(rows).T
    out["S&P 500"] = pd.Series(SP500)
    return out


def reality(table: pd.DataFrame, yearly: pd.DataFrame) -> None:
    banner("STEP 4 - CLOSER TO REALITY: TURNOVER, COSTS, SMALL STOCKS, SIZE WEIGHTS")

    # (a) Turnover and trading costs.
    trade = {q: trades(table, q) for q in (1, 5)}
    turnover = pd.DataFrame({f"Q{q}": {label(y): t["traded"].sum() / 2 for y, t in trade[q].items()
                                        if y > YEARS[0]} for q in (1, 5)})
    print("(a) One-way turnover - share of the portfolio replaced each year:\n")
    print(turnover.to_string(float_format=lambda v: f"{v:.0%}"))

    def yearly_cost(q: int, flat: float | None) -> pd.Series:
        return pd.Series({y: (t["traded"] * (flat if flat is not None else t["cost"])).sum() * 100
                          for y, t in trade[q].items()})

    rows = {"no costs": {"Q5 long only": yearly["Q5"].mean(),
                         "long leg": (yearly["Q5"] - yearly["universe"]).mean(),
                         "long-short": yearly["Q5 - Q1"].mean()}}
    for flat in FLAT_COSTS + [None]:
        c5, c1 = yearly_cost(5, flat), yearly_cost(1, flat)
        name = f"{flat * 1e4:.0f} bp per trade" if flat is not None else "by company size"
        rows[name] = {"Q5 long only": (yearly["Q5"] - c5).mean(),
                      "long leg": (yearly["Q5"] - c5 - yearly["universe"]).mean(),
                      "long-short": (yearly["Q5 - Q1"] - c5 - c1).mean()}
    sized = yearly["Q5 - Q1"] - yearly_cost(5, None) - yearly_cost(1, None)
    for fee in BORROW_FEES:
        rows[f"by size + {fee:.0%} borrow fee"] = {
            "Q5 long only": np.nan, "long leg": np.nan,
            "long-short": (sized - fee * 100).mean()}
    print("\nAverage yearly return after trading costs (%; first year pays the full\n"
          "purchase). 'by company size' charges "
          + ", ".join(f"{c * 1e4:.0f} bp" for _, c in SIZE_COST)
          + " per trade for\ncompanies above $10B, $2B, $300M and below:\n")
    print(pd.DataFrame(rows).T.to_string(float_format=lambda v: f"{v:+.1f}", na_rep="-"))

    # (b) Without the smallest companies.
    rows = {"all companies": spreads(table)}
    for limit in CAP_LIMITS:
        rows[f"market cap >= ${limit / 1e9:g}B"] = spreads(reranked(table[table["Market Cap"] >= limit]))
    print("\n(b) Leaving out small companies (fifths re-cut within what is left;\n"
          "average yearly %, equal weights, no costs):\n")
    print(pd.DataFrame(rows).T.to_string(formatters={
        "stocks/yr": "{:.0f}".format, "LS years > 0": "{:.0f}/5".format,
        **{c: "{:+.1f}".format for c in ["Q5", "universe", "long leg", "short leg", "long-short"]}}))

    # (c) Weight by size, the way an index fund holds stocks.
    cw = cap_weighted(table)
    cw["Q5 - universe"] = cw["Q5"] - cw["universe"]
    cw["Q5 - S&P 500"] = cw["Q5"] - cw["S&P 500"]
    cw["Q5 - Q1"] = cw["Q5"] - cw["Q1"]
    show = cw.rename(index=label)
    show.loc["average"] = cw.mean()
    print("\n(c) Weighted by market cap (sector-neutral), all companies with a valid\n"
          f"market cap (values above ${MAX_MARKET_CAP / 1e12:.1f} trillion are errors and left out),\n"
          "no costs (%):\n")
    print(show.to_string(float_format=lambda v: f"{v:+.1f}"))
    print("\n  years > 0: " + ", ".join(f"{c} {int(v)}/5" for c, v in
                                      (cw[["Q5 - universe", "Q5 - S&P 500", "Q5 - Q1"]] > 0)
                                      .sum().items()))
    if REAL_NOTES:
        print(f"\nWhat to notice:\n{REAL_NOTES}")
    cw.rename(index=label).to_csv(RESULTS / "cap_weighted.csv", float_format="%.2f")


# ===========================================================================
# STEP 5 - WHAT FIVE YEARLY RETURNS CANNOT TELL US
# ===========================================================================
def sharpe_se(sr: float, n: int, per_year: int = 1) -> float:
    """Standard error of a Sharpe ratio estimated from n returns (Lo, 2002).

    For i.i.d. returns, SE of the per-period Sharpe = sqrt((1 + SR^2/2) / n).
    Expressed per YEAR, with `per_year` returns a year, that becomes
    sqrt((1 + SR_year^2 / (2 x per_year)) / years).
    """
    years = n / per_year
    return np.sqrt((1 + sr ** 2 / (2 * per_year)) / years)


def limits(panel: pd.DataFrame, table: pd.DataFrame, yearly: pd.DataFrame,
           legs: pd.DataFrame) -> None:
    banner("STEP 5 - WHAT FIVE YEARLY RETURNS CANNOT TELL US")
    n = len(yearly)

    # (a) How precise are the numbers?
    series = {"long-short (Q5 - Q1)": legs["long-short (Q5 - Q1)"],
              "long leg (Q5 - univ.)": legs["long leg (Q5 - univ.)"],
              "long only, Q5": yearly["Q5"], "universe": yearly["universe"]}
    rows = {}
    for name, r in series.items():
        sr = r.mean() / r.std()
        se = sharpe_se(sr, n)
        t = r.mean() / (r.std() / np.sqrt(n))
        rows[name] = {"mean / std": sr, "SE": se, "95% low": sr - 1.96 * se,
                      "95% high": sr + 1.96 * se, "t-stat of mean": t,
                      "p-value": 2 * sps.t.sf(abs(t), df=n - 1)}
    print(f"(a) Precision. A ratio from {n} yearly returns, with its standard error\n"
          "    and 95% range (Lo 2002), and a t-test of the mean (df = 4):\n")
    print(pd.DataFrame(rows).T.to_string(formatters={
        "mean / std": "{:+.2f}".format, "SE": "{:.2f}".format, "95% low": "{:+.2f}".format,
        "95% high": "{:+.2f}".format, "t-stat of mean": "{:+.2f}".format,
        "p-value": "{:.3f}".format}))

    print("\n    Years of history needed before a TRUE yearly Sharpe ratio is\n"
          "    distinguishable from 0 (95% range excludes 0):\n")
    need = {}
    for sr in [0.5, 1.0]:
        need[f"true Sharpe {sr}"] = {
            f"yearly data": 1.96 ** 2 * (1 + sr ** 2 / 2) / sr ** 2,
            f"monthly data": 1.96 ** 2 * (1 + sr ** 2 / 24) / sr ** 2,
        }
    print(pd.DataFrame(need).T.to_string(float_format=lambda v: f"{v:.1f} years"))

    # (b) Timing: when was the report actually public?
    print("\n(b) Timing. Each report year's return runs January 1 - December 31 of\n"
          "    the NEXT year. But a December year-end report (10-K) is due 60-90\n"
          "    days later - so for the first 2-3 months (17-25% of the holding\n"
          "    year) the portfolio uses information nobody had yet. Earnings are\n"
          "    usually announced in January-February, and the price reacts then -\n"
          "    inside our holding period. Yearly files cannot measure how much of\n"
          "    the spread that is; P6 fixes it with each filing's real date.")

    # (c) Survivorship: who is missing?
    names = set(zip(panel["Ticker"], panel[YEAR]))
    early = table[table[YEAR] < YEARS[-1]]
    gone = pd.Series([(tk, y + 1) not in names for tk, y in zip(early["Ticker"], early[YEAR])],
                     index=early.index)
    crash = (table[RETURN] <= -90).groupby(table["fifth"]).sum()
    print("\n(c) Survivorship. Clues from the data itself:\n")
    print(f"    rows with NO next-year return: {panel[RETURN].isna().sum()} of {len(panel):,}")
    print("    share of companies missing from the NEXT year's file, by fifth: "
          + ", ".join(f"Q{int(q)} {v:.1%}" for q, v in gone.groupby(early["fifth"]).mean().items()))
    print("    stocks that lost 90% or more, by fifth: "
          + ", ".join(f"Q{int(q)} {int(v)}" for q, v in crash.items()))
    print("    companies per report year (cleaned): "
          + ", ".join(f"{y} {c:,}" for y, c in panel.groupby(YEAR).size().items()))
    if LIMIT_NOTES:
        print(f"\nWhat to notice:\n{LIMIT_NOTES}")


def main() -> None:
    panel = load_panel()
    table = build(panel)
    treatments = clean_returns(table)
    yearly = portfolios(table, treatments)
    legs = long_short(table, yearly)
    reality(table, yearly)
    limits(panel, table, yearly, legs)


if __name__ == "__main__":
    main()
