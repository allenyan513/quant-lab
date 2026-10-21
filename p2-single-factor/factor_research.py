"""
factor_research.py  (P2 - single-factor research on the factor zoo)
===================================================================
No model yet. Each factor on its own: if we ranked stocks by this ONE number,
would the ranking have been any good?

    python factor_research.py                   # every factor in the zoo
    python factor_research.py --family Value    # one family at a time
    python factor_research.py --family "Size & safety"

    STEP 1  Build the factors and check them
    STEP 2  Rank IC, year by year
    STEP 3  Quintile returns: what the ranking would have earned
    STEP 4  Which factors tell the same story? (correlation clusters)
            and how sector-heavy is each factor?

Families: Value, Quality, Investment, Size & safety, Momentum (see factors.py).
"""

from __future__ import annotations

import argparse
import warnings
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from factors import FACTORS, FAMILIES, Factor, factor_scores, raw_values
from scipy.cluster.hierarchy import fcluster, leaves_list, linkage
from scipy.spatial.distance import squareform
from stock_data import RETURN, SECTOR, YEAR, load_panel

HERE = Path(__file__).resolve().parent
PLOTS = HERE / "plots"
RESULTS = HERE / "results"

# What to notice in each family's results. Written AFTER running that family,
# so each note describes the numbers actually printed above it.
FAMILY_NOTES: dict[str, str] = {
    "Value": (
        "  -> A clear split. Value measured against PROFIT or CASH PAID OUT works\n"
        "     (earnings yield, net payout yield, FCF yield, dividend yield: right\n"
        "     in all 5 years). Value measured against SALES or BOOK VALUE does not\n"
        "     (sales-to-price and book-to-market average ~0).\n"
        "  -> Why? A company with sales or assets but no profit can look 'cheap'\n"
        "     on sales or book - and such companies did badly here. Earnings yield\n"
        "     is negative for a loss-maker, so it pushes them to the bottom. In\n"
        "     this data, 'cheap' only pays when the company is also profitable:\n"
        "     value and quality are partly the same story.\n"
        "     Checked: among the 'cheapest' 20% by book-to-market or sales-to-\n"
        "     price, 37% are loss-makers (29% across all companies); among the\n"
        "     cheapest 20% by earnings yield, 1%.\n"
        "  -> Look down the 2015 -> 2016 column: EVERY value factor is strongly\n"
        "     positive (+0.18 to +0.28). That was a big rebound year for cheap\n"
        "     stocks (energy, banks). Value factors rise and fall TOGETHER, so\n"
        "     eight of them are not eight independent bets.\n"
        "  -> About half the companies pay no dividend, so dividend yield mostly\n"
        "     separates payers from non-payers; ties share the same rank.\n"
        "  -> Now read 'IC if profitable': among profitable companies, no value\n"
        "     factor helps, and several turn NEGATIVE (EBITDA-to-EV -0.117,\n"
        "     sales-to-price -0.093). Once losses are out of the picture, the\n"
        "     CHEAPER companies did worse - the late 2010s were growth's years."
    ),
    "Quality": (
        "  -> CORRECTED after the Size & safety round. Look at the benchmark\n"
        "     'Profitable (yes/no)': just knowing whether a company made a profit\n"
        "     gives mean IC +0.169, right in all 5 years - as strong as ANY\n"
        "     profitability measure. Profitable companies' median next-year return\n"
        "     was +7.4%; loss-makers' -8.4%.\n"
        "  -> Then read 'IC if profitable': among profitable companies, ROA, ROE,\n"
        "     earnings yield and the F-score are all close to 0. Most of the\n"
        "     profit signal is 'avoid loss-makers' (and, among loss-makers,\n"
        "     'smaller losses beat bigger ones') - not 'more profit is better'.\n"
        "  -> What still works INSIDE the profitable group: FCF margin (+0.089,\n"
        "     right in 5 of 5 years) and net margin (+0.051) - cash-based and\n"
        "     margin-based measures.\n"
        "  -> The F-score has the highest ICIR (~+10), but on only 4 years and\n"
        "     with a std of 0.011 that is partly luck; its IC (+0.11) is below\n"
        "     the yes/no benchmark. (Piotroski designed it for cheap stocks.)\n"
        "  -> HOW REAL the profit is (accruals, income quality) does NOT work.\n"
        "     Accruals is even reversed every year - checked why: the 20% with the\n"
        "     'best' (lowest) accruals are 76% loss-makers (34% overall). A big\n"
        "     non-cash loss, such as a write-down, puts profit far below cash\n"
        "     flow. Among PROFITABLE companies only, its IC is -0.009: zero.\n"
        "     Sloan's accrual effect, famous in the 1990s, has faded since 2000.\n"
        "  -> Gross profitability (Novy-Marx) is weak here. A possible reason, to\n"
        "     test in P3: banks, REITs and utilities have very low gross profit\n"
        "     per dollar of assets (heavy balance sheets) - and those sectors did\n"
        "     well in these years."
    ),
    "Investment": (
        "  -> Only SHARE ISSUANCE works (right in all 5 years), as the literature\n"
        "     says. But is it a new story? Checked by splitting the companies:\n"
        "         all +0.128 | profitable only +0.030 | loss-makers only +0.153\n"
        "     The biggest issuers are 66% loss-makers (34% overall), and its rank\n"
        "     correlation with ROE is +0.43. So it is MOSTLY the profitability\n"
        "     story again - with one extra: among loss-makers it separates the\n"
        "     ones that keep selling shares to fund their losses (worse still).\n"
        "  -> The classic INVESTMENT effect is absent: asset growth, capex growth\n"
        "     and debt change are all close to zero.\n"
        "  -> Past SALES GROWTH is reversed: faster-growing companies did better.\n"
        "     The slowest growers (the 'best' score) are 64% loss-makers, and\n"
        "     energy + basic materials are 22% of them (12% overall). 'Low growth'\n"
        "     here means SHRINKING - the 2014-2016 commodity bust - not 'boring\n"
        "     and undervalued' as in Lakonishok, Shleifer & Vishny.\n"
        "  -> R&D intensity is negative, worst in 2015 -> 2016 (-0.24): its top 20%\n"
        "     is 74% loss-makers and 49% healthcare - mostly biotech, which fell\n"
        "     hard that year. Among profitable companies it is weakly positive.\n"
        "  -> Lesson: SPLIT THE SAMPLE before trusting a factor. Looking within\n"
        "     profitable and loss-making companies separately showed that three\n"
        "     of these 'investment' signals were really about profitability."
    ),
    "Size & safety": (
        "  -> The DISTRESS PUZZLE holds: the two bankruptcy-risk measures work, and\n"
        "     SAFER companies did better (interest coverage +0.106, Altman Z\n"
        "     +0.116, right in all 5 years) - not riskier ones, as a 'reward for\n"
        "     risk' theory would predict.\n"
        "  -> Both contain profit (EBIT), yet both keep working INSIDE the\n"
        "     profitable group (+0.051, +0.080) - Altman Z the most of any factor\n"
        "     except FCF margin. Financial strength adds something beyond\n"
        "     'profit or loss'.\n"
        "  -> Pure balance-sheet measures do NOT work: current ratio, debt-to-\n"
        "     equity and leverage are zero or reversed. The most leveraged 20%\n"
        "     are 64% banks, insurers and REITs (22% overall) - but even without\n"
        "     them, leverage stays reversed (-0.047, 0 of 5 years).\n"
        "  -> SIZE is reversed every year - bigger did better - and it is mostly\n"
        "     the loss-maker story again. Loss-makers by market-cap fifth,\n"
        "     smallest to largest: 64%, 45%, 30%, 19%, 10%; median next-year\n"
        "     return: -6.3%, +1.0%, +4.8%, +6.8%, +10.0%. Among profitable\n"
        "     companies only, revenue's IC is +0.001 and market cap's -0.044.\n"
        "     'Small beats big' fails here because the small end is full of\n"
        "     loss-making micro-caps - Asness et al. (2018) found the size effect\n"
        "     returns once such 'junk' is controlled for."
    ),
    "Momentum": (
        "  -> Momentum is WEAK here (+0.053) and fails in 2015 -> 2016 (-0.056).\n"
        "     That year is a textbook MOMENTUM CRASH: the biggest losers of 2015\n"
        "     (a quarter of them energy and materials) gained a median +19.1% in\n"
        "     2016, the biggest winners only +10.9%. When a beaten-down market\n"
        "     rebounds, last year's losers bounce hardest (Daniel & Moskowitz).\n"
        "  -> Stock vs industry: industry momentum (+0.038) and industry-adjusted\n"
        "     momentum (+0.044) are about equal, so here stock momentum is NOT\n"
        "     mainly an industry effect.\n"
        "  -> Is it a NEW story? Mostly not. The biggest past losers are 69%\n"
        "     loss-makers (34% overall); among profitable companies momentum's\n"
        "     IC is -0.015. Prices had already been falling for many of the\n"
        "     companies that the profit factors flag.\n"
        "  -> 'Long-term reversal' is reversed in all 3 years: stocks that FELL two\n"
        "     years ago kept falling. The biggest losers from two years back are\n"
        "     70% loss-makers - failing companies that keep failing, not good\n"
        "     companies that fell too far. (De Bondt & Thaler looked 3-5 years\n"
        "     back; we can only reach 2.)\n"
        "  -> Caveat: this is NOT the standard momentum. The academic version\n"
        "     skips the most recent month and is rebuilt every month; with yearly\n"
        "     files we can do neither. Proper momentum waits for monthly prices\n"
        "     (Phase 2, P7)."
    ),
}


# What to notice in the all-factor story map (STEP 4), written after running.
STORY_NOTES = (
    "  -> Cluster 1 holds 16 of the 40 factors: profitability, the value\n"
    "     factors that contain profit, size, share issuance and the payout\n"
    "     yields. The five profit measures (ROA, ROE, return on capital,\n"
    "     operating profitability, net margin) correlate at |0.81| on average;\n"
    "     market cap and revenue at 0.83. Most of the zoo is ONE story -\n"
    "     'profit or loss' (see the corr w/ profitable column).\n"
    "  -> The second story with real signal is SAFETY (cluster 6: Altman Z and\n"
    "     interest coverage). Its link to cluster 1 is loose: FCF margin and\n"
    "     Altman Z correlate at only +0.27. That pair is the most promising\n"
    "     combination for P4 - two different stories, both alive inside the\n"
    "     profitable group.\n"
    "  -> 40 factors, but only about 8 clusters with a usable signal - and one\n"
    "     of them dominates. The 'breadth' in IR = IC x sqrt(breadth) counts\n"
    "     INDEPENDENT bets, not factors: adding a sixth profit measure adds\n"
    "     almost nothing.\n"
    "  -> SECTOR: every factor is tilted (a random fifth scores 0.04). The\n"
    "     worst fifth of the profit factors holds ~3x healthcare's normal\n"
    "     weight - the loss-making biotechs. So 'avoid loss-makers' is partly\n"
    "     'avoid biotech', and P3 must check whether it works WITHIN sectors.\n"
    "     Gross profitability's worst fifth is 2.6x financials, supporting the\n"
    "     Quality-round hypothesis. The least sector-driven signals: market cap\n"
    "     (0.14), Altman Z (0.20), momentum (0.22), share issuance (0.24).\n"
    "  -> Industry momentum's tilt (0.79) is by construction: every stock in a\n"
    "     sector gets the same value."
)

# What to notice in each family's quintile results (written after running).
QUINTILE_NOTES: dict[str, str] = {
    "Value": (
        "  -> EBITDA-to-EV and cash-flow-to-price are an upside-down U: a terrible\n"
        "     Q1 (-20.3, -17.3), a fine middle, then Q5 BELOW the middle (-1.2,\n"
        "     -1.7). The very cheapest fifth is not the best - and inside the\n"
        "     profitable group their spread turns negative (-10.7, -3.7).\n"
        "  -> Book-to-market is flat: +1.7, +0.7, +0.3, +2.5, +0.1. No signal at all.\n"
        "  -> Dividend yield has no Q1: the 52% who pay nothing tie at zero and\n"
        "     form Q2 (-7.4). Its real comparison is payers (Q3-Q5, +2.9 to +5.5)\n"
        "     vs non-payers - fifths are the wrong tool for such a factor."
    ),
    "Quality": (
        "  -> Read the 'top gap' column. Most profit factors stop rising after Q3\n"
        "     (ROA -0.2, ROE -1.8): beyond the middle, more profit adds nothing.\n"
        "     FCF margin is the exception: top gap +5.0 and the largest spread\n"
        "     inside the profitable group (+6.5) - the closest thing to a real\n"
        "     staircase among the profit factors.\n"
        "  -> Payout ratio: 52% of companies pay nothing and tie at zero, so they\n"
        "     all land in one fifth (Q2, -7.7) - the worst one. Q1 holds the few\n"
        "     with a NEGATIVE ratio (a dividend paid despite a loss). Payers (Q4,\n"
        "     Q5: +5.8, +3.9) beat non-payers by over 10 points."
    ),
    "Investment": (
        "  -> Share issuance is a near staircase (3.2 of 4 steps up): -11.9, -0.9,\n"
        "     +2.4, +2.5, +3.4. The heaviest issuers are the losers.\n"
        "  -> Asset growth and sales growth 1y are an upside-down U: the SLOWEST\n"
        "     growers (Q5, the theory's favourites) are the worst fifth (-7.7,\n"
        "     -5.6) - shrinking companies, as the IC notes found."
    ),
    "Size & safety": (
        "  -> The reversed factors fail at ONE end: market cap's Q5 (the smallest\n"
        "     fifth) is -11.4 while Q1-Q4 are within a few points of each other.\n"
        "     The size 'effect' here is really 'the smallest fifth is a disaster'.\n"
        "  -> Altman Z-score and interest coverage: Q1 (most fragile) -18.9 and\n"
        "     -17.4, but Q5 (safest) is slightly BELOW the middle. Avoid the most\n"
        "     fragile; being extremely safe earns nothing extra."
    ),
    "Momentum": (
        "  -> Momentum is an upside-down U: Q1 (biggest past losers) -11.7, but Q5\n"
        "     (biggest past winners) -3.3, below the middle (+4.5). Last year's\n"
        "     biggest winners did NOT keep winning; last year's biggest losers\n"
        "     kept losing.\n"
        "  -> Long-term reversal: its Q5 (biggest losers two years ago) is -15.8 -\n"
        "     the worst single fifth in this whole table."
    ),
}


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def label(year: int) -> str:
    return f"{year} -> {year + 1}"


def slug(text: str) -> str:
    """'Size & safety' -> 'size_safety', for file names."""
    return "_".join(text.lower().replace("&", " ").split())


# ===========================================================================
# STEP 1 - BUILD THE FACTORS AND CHECK THEM
# ===========================================================================
def build(panel: pd.DataFrame, factors: list[Factor]) -> pd.DataFrame:
    banner(f"STEP 1 - BUILD {len(factors)} FACTORS AND CHECK THEM")

    print("The factors and their directions, fixed BEFORE looking at results:\n")
    for f in factors:
        arrow = "higher" if f.direction > 0 else "lower "
        print(f"  {f.name:<20} {f.family:<14} {arrow} is better - {f.reason}")
        print(f"  {'':<20} {'':<14} source: {f.source}")

    raw = raw_values(panel, factors)
    coverage = raw.notna().groupby(panel[YEAR]).mean().T
    print("\nCoverage - share of companies with a value, by report year:\n")
    print(coverage.to_string(float_format=lambda v: f"{v:.0%}"))
    print(
        "\n  -> A factor is missing for a company when an input is blank, or when\n"
        "     it divides by a value that is zero or negative (see ratio() in\n"
        "     factors.py) - for example a negative book value or enterprise value."
    )

    if "Momentum" in raw.columns:
        example = panel.loc[panel["Ticker"] == "AAPL", ["Ticker", YEAR, RETURN]].copy()
        example["Momentum"] = raw.loc[example.index, "Momentum"]
        print("\nHow momentum is built - Apple as an example:\n")
        print(example.to_string(index=False, float_format=lambda v: f"{v:+.1f}%"))
        print(
            "\n  -> Read it diagonally: each row's next_year_return reappears one row\n"
            "     down as Momentum. The 2017 row's momentum, +48.0%, is Apple's price\n"
            "     change during 2017, taken from the 2016 row. The 2017 row's own\n"
            "     next_year_return, -7.1%, is what we are trying to predict.\n"
            "  -> Momentum is missing in 2014: there is no 2013 file to take it from."
        )

    scores = factor_scores(panel, factors)
    # "profitable" is kept alongside the scores for the split check in STEP 2.
    profitable = (panel["Net Income"] > 0).rename("profitable")
    table = pd.concat([panel[["Ticker", YEAR, SECTOR, RETURN]], profitable, scores], axis=1)
    print(f"\nFactor table: {table.shape[0]} rows x {len(factors)} factor scores")
    print("(score = direction x value, so for every factor HIGHER SCORE = BETTER)")
    return table


# ===========================================================================
# STEP 2 - RANK IC, YEAR BY YEAR
# ===========================================================================
def rank_ic(table: pd.DataFrame, factors: list[Factor], name: str) -> pd.DataFrame:
    banner(f"STEP 2 - RANK IC, YEAR BY YEAR  ({name})")
    names = [f.name for f in factors]

    # One Rank IC per factor per year: the Spearman correlation between the
    # factor score and the next-year return, among THAT year's companies only.
    # corrwith() skips a company where either number is missing.
    ic = pd.DataFrame({
        year: g[names].corrwith(g[RETURN], method="spearman")
        for year, g in table.groupby(YEAR)
    })

    summary = pd.DataFrame({
        "family": [f.family for f in factors],
        "mean IC": ic.mean(axis=1),
        "std": ic.std(axis=1),
        "years": ic.notna().sum(axis=1),
        "years > 0": (ic > 0).sum(axis=1),
    }, index=names)
    summary["ICIR"] = summary["mean IC"] / summary["std"]
    # t-statistic of the mean IC: is it far enough from 0 to rule out luck?
    summary["t-stat"] = summary["ICIR"] * np.sqrt(summary["years"])

    # The split check, made routine: the same mean IC, but computed among
    # PROFITABLE companies only. Most of the profit signal turned out to be
    # "profit vs loss" (see the Size & safety notes); a factor that still
    # works INSIDE the profitable group is telling us something more.
    inside = table[table["profitable"]]
    with warnings.catch_warnings():
        # Inside this group "Profitable (yes/no)" is always 1 - a constant,
        # whose correlation is undefined (shown as "-"). That is expected.
        warnings.simplefilter("ignore")
        summary["IC if profitable"] = pd.DataFrame({
            year: g[names].corrwith(g[RETURN], method="spearman")
            for year, g in inside.groupby(YEAR)
        }).mean(axis=1)
    summary = summary.sort_values("ICIR", ascending=False)
    ic = ic.loc[summary.index]

    print("Rank IC of each factor score with the next-year return:\n")
    print(ic.rename(columns=label).to_string(float_format=lambda v: f"{v:+.3f}", na_rep="   -"))
    print("\nSummary, best ICIR first:\n")
    print(summary.to_string(formatters={
        "mean IC": "{:+.3f}".format, "std": "{:.3f}".format,
        "years": "{:.0f}".format, "years > 0": "{:.0f}".format,
        "ICIR": "{:+.2f}".format, "t-stat": "{:+.1f}".format,
        "IC if profitable": "{:+.3f}".format,
    }, na_rep="-"))

    always_right = summary.index[summary["years > 0"] == summary["years"]].tolist()
    always_wrong = summary.index[summary["years > 0"] == 0].tolist()
    print(
        "\nHow to read it:\n"
        "  mean IC   - how strong the ranking is on average (0 = no relation)\n"
        "  ICIR      - mean / std: how DEPENDABLE it is from year to year\n"
        "  years > 0 - in how many years the theory's direction was right\n"
        "  t-stat    - ICIR x sqrt(years). Above ~2 usually means 'not luck' -\n"
        "              but with 5 years, treat it as a rough guide only.\n"
        "  IC if profitable - mean IC among profitable companies only. Near 0\n"
        "              = the factor mostly just separates profit from loss.\n"
        f"\n  Theory right in EVERY year : {', '.join(always_right) or '(none)'}\n"
        f"  Theory wrong in EVERY year : {', '.join(always_wrong) or '(none)'}\n"
        "  (A reversed factor is NOT flipped here: choosing a direction from the\n"
        "   test results would be look-ahead. P4 sets directions from past years.)"
    )
    for family in summary["family"].unique():
        if family in FAMILY_NOTES:
            print(f"\nWhat to notice - {family}:\n{FAMILY_NOTES[family]}")

    plot_ic(ic, summary, name)
    RESULTS.mkdir(exist_ok=True)
    ic.rename(columns=label).join(summary).to_csv(RESULTS / f"rank_ic_{slug(name)}.csv",
                                                  float_format="%.4f")
    return summary


def plot_ic(ic: pd.DataFrame, summary: pd.DataFrame, name: str) -> None:
    PLOTS.mkdir(exist_ok=True)
    height = 1.5 + 0.45 * len(ic)
    fig, (ax_heat, ax_bar) = plt.subplots(
        1, 2, figsize=(14, height), gridspec_kw={"width_ratios": [1.6, 1]}, sharey=True)
    values = ic.to_numpy()
    image = ax_heat.imshow(values, cmap="RdBu", vmin=-0.3, vmax=0.3, aspect="auto")
    ax_heat.set_xticks(range(ic.shape[1]), [label(y) for y in ic.columns], rotation=30)
    ax_heat.set_yticks(range(ic.shape[0]), ic.index)
    for i in range(ic.shape[0]):
        for j in range(ic.shape[1]):
            v = values[i, j]
            ax_heat.text(j, i, "-" if np.isnan(v) else f"{v:+.2f}", ha="center",
                         va="center", fontsize=9, color="white" if abs(v) > 0.2 else "black")
    ax_heat.set_title(f"{name}: Rank IC by year (blue = theory right)")
    fig.colorbar(image, ax=ax_heat, fraction=0.04)

    y = np.arange(len(summary))
    colours = ["#30638e" if v > 0 else "#d1495b" for v in summary["ICIR"]]
    ax_bar.barh(y, summary["ICIR"], color=colours)
    ax_bar.axvline(0, color="black", linewidth=1)
    for yi, v in enumerate(summary["ICIR"]):
        ax_bar.text(v + (0.1 if v >= 0 else -0.1), yi, f"{v:+.1f}", va="center",
                    ha="left" if v >= 0 else "right", fontsize=9)
    ax_bar.set_xlim(min(summary["ICIR"].min(), 0) - 1.8, max(summary["ICIR"].max(), 0) + 1.8)
    ax_bar.set_title("ICIR = mean IC / std")
    fig.tight_layout()
    path = PLOTS / f"rank_ic_{slug(name)}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 3 - QUINTILE RETURNS: WHAT THE RANKING WOULD HAVE EARNED
# ===========================================================================
# Factors shown in the quintile chart: a mix of winners, losers and nulls.
SHOWCASE = ["ROA", "FCF margin", "Altman Z-score", "Earnings yield", "Share issuance",
            "Momentum", "Book-to-market", "Market cap"]
MIN_STOCKS = 100   # fewer values than this in a year -> skip that year
MIN_GROUP = 30     # a fifth with fewer companies than this is left blank


def quintile_medians(table: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """Median next-year return of each fifth, MINUS that year's market median.

    One row per (factor, year), one column per quintile (1 = lowest score,
    5 = highest). Subtracting the year's median stock removes the market's
    mood (P0), so a good year and a bad year can be averaged together.
    """
    out = {}
    for year, g in table.groupby(YEAR):
        market = g[RETURN].median()
        for name in names:
            d = g[[name, RETURN]].dropna()
            if len(d) < MIN_STOCKS:     # e.g. momentum in 2014: no data
                continue
            # Fifths by PERCENTILE RANK. Tied companies get the same (average)
            # rank, so they always land in the same fifth: the 52% with a zero
            # payout ratio all go together, instead of being split by the order
            # of rows in the file. The price: fifths can be unequal in size, or
            # even empty (shown as missing).
            percentile = d[name].rank(method="average", pct=True)
            quintile = np.ceil(percentile * 5).clip(1, 5).astype(int)
            groups = d.groupby(quintile)[RETURN]
            medians = groups.median().where(groups.size() >= MIN_GROUP).reindex(range(1, 6))
            out[(name, year)] = medians - market
    return pd.DataFrame(out).T


def quintile_returns(table: pd.DataFrame, factors: list[Factor], name: str) -> pd.DataFrame:
    banner(f"STEP 3 - QUINTILE RETURNS  ({name})")
    # A yes/no factor has only two values, so it cannot be cut into five.
    names = [f.name for f in factors if table[f.name].nunique() > 5]

    q_all = quintile_medians(table, names)
    q_profitable = quintile_medians(table[table["profitable"]], names)
    spread = (q_all[5] - q_all[1]).unstack()            # factor x year
    spread_profitable = (q_profitable[5] - q_profitable[1]).unstack()
    rises = q_all.diff(axis=1).iloc[:, 1:].gt(0).sum(axis=1).unstack()

    summary = pd.DataFrame({f"Q{i}": q_all[i].unstack().mean(axis=1) for i in range(1, 6)})
    summary["Q5-Q1"] = spread.mean(axis=1)
    summary["bottom gap"] = summary["Q3"] - summary["Q1"]   # how bad the worst fifth is
    summary["top gap"] = summary["Q5"] - summary["Q3"]      # how good the best fifth is
    summary["years > 0"] = (spread > 0).sum(axis=1)
    summary["years"] = spread.notna().sum(axis=1)
    summary["steps up"] = rises.mean(axis=1)                 # of 4: Q1->Q2->...->Q5
    summary["Q5-Q1 if profitable"] = spread_profitable.mean(axis=1)
    summary = summary.sort_values("Q5-Q1", ascending=False)

    print("Median next-year return of each fifth, MINUS that year's median stock,\n"
          "in percentage points, averaged over the years (Q1 = lowest score):\n")
    points = "{:+.1f}".format
    print(summary.to_string(formatters={
        **{c: points for c in ["Q1", "Q2", "Q3", "Q4", "Q5", "Q5-Q1", "bottom gap",
                               "top gap", "Q5-Q1 if profitable"]},
        "years > 0": "{:.0f}".format, "years": "{:.0f}".format, "steps up": "{:.1f}".format,
    }))

    strong = summary[summary["Q5-Q1"] > 10]
    lopsided = strong[strong["bottom gap"] > strong["top gap"]]
    print(
        "\nHow to read it:\n"
        "  Q1..Q5     - each fifth's median return minus the market's median (pp)\n"
        "  Q5-Q1      - the LONG-SHORT spread: buy the best fifth, sell the worst\n"
        "  bottom gap - Q3 - Q1: how much WORSE the worst fifth is than the middle\n"
        "  top gap    - Q5 - Q3: how much BETTER the best fifth is than the middle\n"
        "  steps up   - of the 4 steps Q1->Q2->Q3->Q4->Q5, how many go up (4 = a\n"
        "               perfectly rising staircase), averaged over the years\n"
        f"\n  -> {len(lopsided)} of the {len(strong)} factors with a spread above 10 points get\n"
        "     MORE of it from the bottom (a terrible worst fifth) than from the top.\n"
        "     These factors are better at spotting LOSERS than WINNERS.\n"
        "  -> For an investor who can only BUY (no short selling), that matters:\n"
        "     simply avoiding the worst fifth captures most of the benefit;\n"
        "     buying the 'best' fifth adds little on top of buying the middle."
    )
    for family in dict.fromkeys(f.family for f in factors):
        if family in QUINTILE_NOTES:
            print(f"\nWhat to notice - {family}:\n{QUINTILE_NOTES[family]}")

    plot_quintiles(summary, name)
    summary.to_csv(RESULTS / f"quintiles_{slug(name)}.csv", float_format="%.2f")
    return summary


def plot_quintiles(summary: pd.DataFrame, name: str) -> None:
    shown = [f for f in SHOWCASE if f in summary.index] or list(summary.index[:8])
    cols = 4
    rows = int(np.ceil(len(shown) / cols))
    fig, axes = plt.subplots(rows, cols, figsize=(4 * cols, 3.4 * rows), squeeze=False,
                             sharey=True)
    for ax, factor in zip(axes.flat, shown):
        values = summary.loc[factor, ["Q1", "Q2", "Q3", "Q4", "Q5"]].to_numpy(dtype=float)
        colours = ["#00798c" if v >= 0 else "#d1495b" for v in values]
        ax.bar(range(1, 6), values, color=colours)
        ax.axhline(0, color="black", linewidth=0.8)
        ax.set_title(f"{factor}\nQ5-Q1 {summary.loc[factor, 'Q5-Q1']:+.1f} pp", fontsize=10)
        ax.set_xticks(range(1, 6), ["Q1\nworst", "Q2", "Q3", "Q4", "Q5\nbest"], fontsize=8)
    for ax in list(axes.flat)[len(shown):]:
        ax.axis("off")
    for ax in axes[:, 0]:
        ax.set_ylabel("median return vs market (pp)")
    fig.suptitle(f"{name}: median next-year return by fifth of factor score "
                 "(minus the year's median stock, averaged over years)", fontsize=12)
    fig.tight_layout()
    path = PLOTS / f"quintiles_{slug(name)}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 4 - WHICH FACTORS TELL THE SAME STORY? HOW SECTOR-HEAVY IS EACH?
# ===========================================================================
CLUSTER_DISTANCE = 0.6   # join factors whose average |correlation| is >= 0.4


def factor_correlation(table: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """Rank correlation between factor SCORES, within each year, then averaged.

    Within each year, as always - mixing years would mix market moods (P1).
    A pair with no overlap in any year (income quality exists only for
    profitable companies, where "Profitable (yes/no)" is always 1) is NaN.
    """
    per_year = np.stack([g[names].corr(method="spearman").to_numpy()
                         for _, g in table.groupby(YEAR)])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")          # "mean of empty slice" for that pair
        return pd.DataFrame(np.nanmean(per_year, axis=0), index=names, columns=names)


def clusters(corr: pd.DataFrame) -> tuple[pd.Series, np.ndarray]:
    """Group factors by HOW STRONGLY they move together, ignoring the sign.

    Distance = 1 - |correlation|. The sign is ignored on purpose: market cap
    and ROA are NEGATIVELY correlated (small firms lose money) but tell the
    same story. Average-linkage hierarchical clustering then joins factors
    step by step; we cut the tree at CLUSTER_DISTANCE.
    """
    distance = 1 - corr.abs().to_numpy()
    distance = np.nan_to_num(distance, nan=1.0)   # unknown = unrelated
    np.fill_diagonal(distance, 0)
    tree = linkage(squareform(distance, checks=False), method="average")
    labels = pd.Series(fcluster(tree, t=CLUSTER_DISTANCE, criterion="distance"),
                       index=corr.index, name="cluster")
    return labels, leaves_list(tree)


def sector_tilt(table: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """How different is the sector mix of a factor's worst and best fifth?

    TVD (total variation distance) = half the sum of |group share - market
    share| over the 11 sectors: 0 = same mix as the market, 1 = no overlap.
    A RANDOM fifth scores about 0.04 - anything well above that is a tilt.
    Also: the sector most over-represented in each fifth, as a multiple of
    its market share (x3.0 = three times its normal weight).
    """
    rows = {}
    for name in names:
        tvd = {1: [], 5: []}
        weight = {1: [], 5: []}
        for _, g in table.groupby(YEAR):
            d = g[[name, SECTOR]].dropna()
            if len(d) < MIN_STOCKS:
                continue
            fifth = np.ceil(d[name].rank(method="average", pct=True) * 5).clip(1, 5)
            market = d[SECTOR].value_counts(normalize=True)
            for k in (1, 5):
                group = d.loc[fifth == k, SECTOR]
                if len(group) < MIN_GROUP:
                    continue
                mix = group.value_counts(normalize=True).reindex(market.index, fill_value=0)
                tvd[k].append(0.5 * (mix - market).abs().sum())
                weight[k].append(mix / market)
        row = {}
        for k in (1, 5):
            row[f"TVD Q{k}"] = np.mean(tvd[k]) if tvd[k] else np.nan
            if weight[k]:
                w = pd.concat(weight[k], axis=1).mean(axis=1)
                row[f"Q{k} most overweight"] = f"{w.idxmax()} x{w.max():.1f}"
            else:
                row[f"Q{k} most overweight"] = "-"
        rows[name] = row
    tilt = pd.DataFrame(rows).T
    tilt["max TVD"] = tilt[["TVD Q1", "TVD Q5"]].max(axis=1)
    return tilt


def story_map(table: pd.DataFrame, factors: list[Factor], ic_summary: pd.DataFrame,
              name: str) -> pd.DataFrame:
    banner(f"STEP 4 - WHICH FACTORS TELL THE SAME STORY?  ({name})")
    names = [f.name for f in factors]
    if len(names) < 3:
        print("(too few factors to cluster)")
        return pd.DataFrame()

    corr = factor_correlation(table, names)
    labels, order = clusters(corr)
    tilt = sector_tilt(table, [n for n in names if table[n].nunique() > 5])

    groups = pd.DataFrame({
        "cluster": labels,
        "ICIR": ic_summary["ICIR"].reindex(names),
        "IC if profitable": ic_summary["IC if profitable"].reindex(names),
        "corr w/ profitable": corr["Profitable (yes/no)"] if "Profitable (yes/no)" in corr else np.nan,
        "max TVD": tilt["max TVD"].reindex(names),
    })
    # Number the clusters by size, biggest first, so "cluster 1" is the big story.
    sizes = groups["cluster"].value_counts()
    renumber = {old: new for new, old in enumerate(sizes.index, start=1)}
    groups["cluster"] = groups["cluster"].map(renumber)
    groups["years"] = ic_summary["years"].reindex(names)
    groups["|ICIR|"] = groups["ICIR"].abs()
    groups = groups.sort_values(["cluster", "|ICIR|"], ascending=[True, False])

    print(f"Clusters of factors whose average |rank correlation| is >= "
          f"{1 - CLUSTER_DISTANCE:.1f} (cluster 1 = the biggest):\n")
    print(groups.drop(columns=["|ICIR|"]).to_string(formatters={
        "cluster": "{:.0f}".format, "ICIR": "{:+.2f}".format,
        "IC if profitable": "{:+.3f}".format, "corr w/ profitable": "{:+.2f}".format,
        "max TVD": "{:.2f}".format, "years": "{:.0f}".format,
    }, na_rep="-"))

    # P4 candidates, by two rules:
    #  1. one REPRESENTATIVE per cluster: the largest |ICIR|, preferring
    #     factors tested in all 5 years (an ICIR from 4 years, like the
    #     F-score's, is less trustworthy). Only if that |ICIR| >= 1.0.
    #  2. any factor whose IC among PROFITABLE companies is >= +0.05 - it adds
    #     something beyond "profit or loss", even inside a big cluster.
    ranked = groups.assign(full=groups["years"] == groups["years"].max())
    ranked = ranked.sort_values(["cluster", "full", "|ICIR|"], ascending=[True, False, False])
    representatives = ranked.groupby("cluster").head(1)
    representatives = representatives[representatives["|ICIR|"] >= 1.0]
    extras = groups[(groups["IC if profitable"] >= 0.05)
                    & ~groups.index.isin(representatives.index)]
    print("\nP4 CANDIDATES\n  rule 1 - one representative per cluster (|ICIR| >= 1.0):")
    for factor, row in representatives.iterrows():
        sign = ("theory right" if row["ICIR"] > 0
                else "REVERSED - its direction must be learned from past years")
        print(f"    cluster {row['cluster']:>2}: {factor:<22} ICIR {row['ICIR']:+.2f}, "
              f"{row['years']:.0f} years - {sign}")
    print("  rule 2 - works INSIDE the profitable group (IC if profitable >= +0.05):")
    for factor, row in extras.iterrows():
        print(f"    cluster {row['cluster']:>2}: {factor:<22} IC if profitable "
              f"{row['IC if profitable']:+.3f}")

    print("\nSector tilt of each factor's worst (Q1) and best (Q5) fifth:\n")
    print(tilt.sort_values("max TVD", ascending=False).to_string(formatters={
        "TVD Q1": "{:.2f}".format, "TVD Q5": "{:.2f}".format, "max TVD": "{:.2f}".format,
    }, na_rep="-"))
    print("\n  TVD: 0 = same sector mix as the market; a random fifth scores ~0.04.\n"
          "  'x3.0' = that sector has three times its market weight in the fifth.")
    if STORY_NOTES and name == "All factors":
        print(f"\nWhat to notice:\n{STORY_NOTES}")

    plot_correlation(corr.iloc[order, order], name)
    groups.join(tilt.drop(columns="max TVD")).to_csv(RESULTS / f"story_map_{slug(name)}.csv",
                                                       float_format="%.3f")
    return groups


def plot_correlation(corr: pd.DataFrame, name: str) -> None:
    size = 4 + 0.32 * len(corr)
    fig, ax = plt.subplots(figsize=(size, size * 0.9))
    image = ax.imshow(corr.to_numpy(), cmap="RdBu", vmin=-1, vmax=1)
    ax.set_xticks(range(len(corr)), corr.columns, rotation=90, fontsize=8)
    ax.set_yticks(range(len(corr)), corr.index, fontsize=8)
    ax.set_title(f"{name}: rank correlation between factor scores\n"
                 "(ordered by cluster; blue = move together, red = opposite)")
    fig.colorbar(image, ax=ax, fraction=0.03)
    fig.tight_layout()
    path = PLOTS / f"correlation_{slug(name)}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Single-factor research on the factor zoo.")
    parser.add_argument("--family", choices=FAMILIES,
                        help="test one family only (default: every factor)")
    args = parser.parse_args()

    factors = [f for f in FACTORS if args.family in (None, f.family)]
    name = args.family or "All factors"

    panel = load_panel()
    table = build(panel, factors)
    ic_summary = rank_ic(table, factors, name)
    quintile_returns(table, factors, name)
    story_map(table, factors, ic_summary, name)


if __name__ == "__main__":
    main()
