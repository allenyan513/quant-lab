"""
sector_neutral.py  (P3 - is the factor real, or just the sector?)
=================================================================
P2 ranked every stock against the WHOLE market. A factor can then look good
for two different reasons:

    sector bet          it prefers some sectors, and those sectors did well
    stock selection     inside the same sector, high scorers beat low scorers

Sector neutralization removes the first and keeps the second: every stock is
compared only with the other stocks in its own sector, in the same year.

    python sector_neutral.py

    STEP 1  How big are sector effects?
    STEP 2  How neutralization works - one factor, a few real companies
    STEP 3  Rank IC before vs after neutralization, all 40 factors
    STEP 4  Inside each sector: the three questions P2 left open
    STEP 5  Quintile returns within sectors
    STEP 6  The story map again, and the P4 candidates
    STEP 7  Winsorizing and standardizing: why Rank IC did not need them
"""

from __future__ import annotations

import warnings
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from factors import FACTORS, Factor, factor_scores, raw_values
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform
from stock_data import RETURN, SECTOR, YEAR, load_panel

HERE = Path(__file__).resolve().parent
PLOTS = HERE / "plots"
RESULTS = HERE / "results"

# A (year, sector) group with fewer values than this is left out of the
# within-sector ranking: ranking 12 companies against each other is mostly
# noise. Every sector has at least ~60 companies a year (see STEP 1).
MIN_SECTOR = 30

# What to notice in each step, written AFTER running, so each note describes
# the numbers printed above it.
SECTOR_NOTES = (
    "  -> Sector moves are big. Healthcare was 35 points below the median stock\n"
    "     in 2015 -> 2016; Energy was 10-28 points below in 4 of the 5 years;\n"
    "     Utilities was above in all 5 (+20 in 2017 -> 2018).\n"
    "  -> Sector alone explains 3-14% of each year's spread in return ranks.\n"
    "     That sounds small, but perfect sector timing would give a Rank IC of\n"
    "     +0.14 to +0.36 - above the best real factor in P2 (+0.169) in 4 of the\n"
    "     5 years. A factor that merely LEANS toward the right sectors can look\n"
    "     good without picking a single good stock.\n"
    "  -> The two worst sectors, Energy and Healthcare, are also the two with\n"
    "     the most loss-makers (45% and 73%; 34% overall). That overlap is\n"
    "     exactly what P3 has to pull apart."
)
EXAMPLE_NOTES = (
    "  -> Banks: leverage 9-10 puts JPM, BAC and WFC at market ranks 0.07-0.10,\n"
    "     the 'worst' end. The whole sector sits there (mean market rank 0.23):\n"
    "     borrowing is the banking business. Within Financial Services, BAC's\n"
    "     0.38 is an ordinary bank. After neutralization the sector mean is 0.50.\n"
    "  -> Apple has the SAME kind of number but the opposite move: leverage 3.4\n"
    "     is average for the market (0.31) but high for a tech company (0.15).\n"
    "     One number, two verdicts - it depends on who the peers are.\n"
    "  -> Returns: Duke Energy rose +12.4% in 2019, but utilities' median rose\n"
    "     +27.4%, so within its sector it ranks 0.27 - a laggard, although its\n"
    "     price went up. JPM's +44.8% vs the banks' +20.0% ranks 0.88."
)
QUINTILE_NOTES = (
    "  -> The spreads shrink but stay large: ROA +24.7 -> +17.8 points, return on\n"
    "     capital +24.5 -> +18.1 (now the biggest). The sector-heavy ones shrink\n"
    "     most: leverage -12.4 -> -4.1, long-term reversal -18.6 -> -11.7.\n"
    "  -> Still lopsided: all 13 factors with a spread above 10 points get more\n"
    "     of it from the worst fifth. 'Avoid the worst fifth of your OWN sector'\n"
    "     is the main lesson again.\n"
    "  -> NEW: within sectors the TOP fifth of the profit measures also pays.\n"
    "     ROA's top gap was -0.2 in P2 and is +5.1 here; return on capital +5.6,\n"
    "     FCF margin +5.4 (both 3.8 of 4 steps up - almost a clean staircase).\n"
    "     Market-wide, 'more profit beyond the middle' looked useless; compared\n"
    "     with its own peers, the most profitable fifth does beat the middle.\n"
    "  -> Altman Z and interest coverage keep their shape: the most fragile fifth\n"
    "     is a disaster (-14.1, -11.0), the safest fifth is BELOW the middle.\n"
    "  -> Inside sectors, the cheapest fifth by book-to-market is -3.4 and the\n"
    "     most expensive +2.9: growth beat value within sectors (1 of 5 years).\n"
    "     The heaviest R&D spenders (-5.7) and the smallest companies (-8.8)\n"
    "     still lag their own sector.\n"
    "  -> Momentum and industry-adjusted momentum are identical here: subtracting\n"
    "     the sector median does not change the order WITHIN a sector -\n"
    "     industry-adjusted momentum simply IS within-sector momentum.\n"
    "  -> 'raw Q5-Q1' is blank for dividend yield and R&D intensity: half the\n"
    "     companies tie at zero, which leaves a market-wide fifth empty (P2's tie\n"
    "     rule). Within sectors the tied group falls differently, so all five\n"
    "     fifths exist."
)
STORY_NOTES = (
    "  -> Cluster 1 is still the profit story (11 factors) - and now includes\n"
    "     Altman Z and interest coverage. Within sectors Altman Z's correlation\n"
    "     with ROA rises from +0.44 to +0.51, enough to cross the 0.4 cut. The\n"
    "     cash-flow measures (FCF margin, FCF yield, cash-flow-to-price) form\n"
    "     their own cluster 2. Market cap and revenue split off from cluster 1,\n"
    "     although their correlation with ROA barely moved (-0.45 -> -0.43).\n"
    "     Borders near the cut are FRAGILE: read a cluster as 'roughly which\n"
    "     story', not as an exact grouping.\n"
    "  -> Rule 1 now picks earnings yield for the profit story (neutral ICIR\n"
    "     +6.85, the steadiest factor in the zoo). Five picks are REVERSED\n"
    "     (accruals, revenue, R&D intensity, sales growth 3y, long-term\n"
    "     reversal) - usable only if P4 learns their direction from past years,\n"
    "     and P2 showed each one is mostly the loss-maker story again.\n"
    "  -> Rule 2 passes only three: Altman Z (+0.074), return on capital (+0.056)\n"
    "     and operating profitability (+0.050). Net margin and interest coverage,\n"
    "     P2 candidates, drop out; so does leverage (Question 3).\n"
    "  -> Theory-direction factors that survive neutralization, one per story:\n"
    "     profit (earnings yield / return on capital), cash flow (FCF margin),\n"
    "     safety (Altman Z), financing (share issuance), payout (dividend yield).\n"
    "     That is the core set to carry into P4."
)
PREP_NOTES = (
    "  -> (a) Fat tails: FCF margin's minimum is -23,256 (a company that lost\n"
    "     2.3 million % of its tiny revenue) against a median of 0.05. One such\n"
    "     company sits 64 standard deviations from the mean.\n"
    "  -> (b) Rank IC is IDENTICAL to four decimals after every transform: any\n"
    "     transform that keeps the order of the stocks gives the same ranks.\n"
    "     That is why P2 and P3 never needed winsorizing or standardizing.\n"
    "  -> (c) Combining is different, because adding uses the SIZES. With plain\n"
    "     z-scores the combination's IC (+0.143) is BELOW FCF margin alone\n"
    "     (+0.182), and it correlates only +0.36 with FCF margin: Altman Z has\n"
    "     taken over. The extreme tail inflates FCF margin's std, so for the\n"
    "     middle 98% of companies its z-score hardly moves; Altman Z's middle 98%\n"
    "     spans about twice as many z units, so it decides the order.\n"
    "  -> Clipping at 1% / 99% is NOT enough for tails this fat (FCF margin's 1%\n"
    "     point is still -53 vs a median of 0.05): Altman Z takes over even more\n"
    "     (+0.91). Ranks fix it - the rank combination is balanced (+0.79 /\n"
    "     +0.78).\n"
    "  -> Even balanced, combining is not automatically better: market-wide the\n"
    "     rank combination (+0.183) only ties FCF margin alone (+0.182), because\n"
    "     Altman Z failed in 2015 -> 2016 (+0.004). Within sectors the\n"
    "     combination (+0.174) does beat both parts (+0.158, +0.122). How and\n"
    "     when combining helps is P4's question.\n"
    "  -> Note the sample: Altman Z is missing for 91% of banks and 87% of REITs,\n"
    "     so these companies are mostly non-financial.\n"
    "  -> Lesson for P4: combine RANKS (within sectors), not raw z-scores."
)
Q1_NOTES = (
    "  -> YES, in every sector. 'Profitable (yes/no)' is positive in all 11\n"
    "     sectors, right in 4 or 5 years in each, and every sector's number is at\n"
    "     least 2.5 times its noise. Profitable companies beat their own\n"
    "     sector's loss-makers by +4 to +28 points.\n"
    "  -> Healthcare is the STRONGEST (+0.22, gap +28 points): loss-making\n"
    "     biotechs lag even the other healthcare companies, not just the market.\n"
    "     Drop Healthcare completely and the neutral IC is still +0.106, right\n"
    "     in 5 of 5 years - so 'avoid loss-makers' is not just 'avoid biotech'.\n"
    "  -> Weakest: Energy and Basic Materials (+0.08). In commodity businesses a\n"
    "     loss often comes from the commodity price, not the company, and it\n"
    "     reverses with the price: in 2015 -> 2016 their loss-makers beat the\n"
    "     profitable ones by 12 and 29 points - P2's momentum crash again.\n"
    "  -> FCF margin is less general: strong in Healthcare (+0.21) and Tech\n"
    "     (+0.19), near zero in Financial Services (+0.04) and Real Estate\n"
    "     (-0.02). Free cash flow means little for a bank, and a REIT's\n"
    "     'capex' is buying buildings. A factor can be right for one kind of\n"
    "     business and meaningless for another. Altman Z, built for\n"
    "     manufacturers, is also ~0 for banks (+0.01, 2 of 5 years).\n"
    "  -> Return on capital is positive in all 11 sectors, mostly 5 of 5 years:\n"
    "     the most universal profit measure here."
)
Q2_NOTES = (
    "  -> The Novy-Marx way works much better: leave out Financials and the raw\n"
    "     IC nearly doubles, +0.061 -> +0.114 (+0.143 without all three heavy-\n"
    "     balance-sheet sectors). P2's 'weak' result was mostly the banks:\n"
    "     gross profit per dollar of assets is not a meaningful number for a\n"
    "     business whose assets are loans.\n"
    "  -> But look at WHERE it works: Healthcare +0.22, Industrials +0.13,\n"
    "     Materials +0.10 - and about 0 in the consumer sectors. A biotech with\n"
    "     no product has no gross profit, so in Healthcare gross profitability\n"
    "     mostly separates revenue-less loss-makers again.\n"
    "  -> And among PROFITABLE non-financials it drops to +0.029. Here, unlike\n"
    "     in Novy-Marx's 1963-2010 sample, gross profitability adds little\n"
    "     beyond 'profit or loss'."
)
Q3_NOTES = (
    "  -> Leverage's leftover reversal is small and NOT reliable: -0.027 without\n"
    "     Financials, t-stat -1.6 in STEP 3, about the same among profitable\n"
    "     (-0.023) and loss-making (-0.014) companies.\n"
    "  -> The fifths show where it comes from: not the MOST leveraged (Q1, +0.7\n"
    "     points vs their sector - no distress penalty), but the LEAST leveraged\n"
    "     (Q5, -3.3 points, 39% loss-makers vs 27-34% in the middle). A company\n"
    "     with almost no debt is often one that CANNOT borrow: a loss-maker\n"
    "     living on cash raised from shareholders. In Healthcare 85% of the\n"
    "     least leveraged fifth lose money; in Basic Materials (junior miners)\n"
    "     54%, Energy 51%.\n"
    "  -> So 'low debt = safe' fails at the bottom end for the same reason as\n"
    "     size and sales growth in P2: the group the theory likes is full of\n"
    "     loss-makers. Leverage is not a stand-alone signal - drop it from P4."
)
COMPARE_NOTES = (
    "  -> Overall: 30 of the 40 factors shrink, and the average |IC| falls from\n"
    "     0.091 to 0.078. Most of the zoo's signal is stock selection, not\n"
    "     sector - but not all of it.\n"
    "  -> QUESTION 1 - is 'avoid loss-makers' just 'avoid biotech'? Mostly NO.\n"
    "     Profitable (yes/no) keeps 78% (+0.169 -> +0.131), FCF margin 76%, ROA\n"
    "     97% - all right in 5 of 5 years. Inside every sector, the loss-makers\n"
    "     still lag their own peers. About a quarter was a sector bet: the\n"
    "     sectors full of loss-makers (Healthcare, Energy) were also the worst\n"
    "     sectors in these years - a bet that happened to pay, with no promise\n"
    "     it pays again. ROA's sector-only IC is +0.001: its +0.150 was almost\n"
    "     pure stock selection.\n"
    "  -> But the signals INSIDE THE PROFITABLE GROUP weaken: FCF margin +0.089\n"
    "     -> +0.057, net margin +0.051 -> +0.022. Part of P2's 'cash-flow quality'\n"
    "     story was sector too. Still >= +0.05 after neutralization, among\n"
    "     profitable companies: Altman Z +0.074 (and it keeps 104% overall - the\n"
    "     most sector-free strong signal), FCF margin +0.057, return on capital\n"
    "     +0.056, operating profitability +0.050 (these last two went UP).\n"
    "  -> QUESTION 2 - gross profitability: +0.061 -> +0.071. Its sector\n"
    "     preference HURT it (sector-only -0.038: it favours consumer and tech\n"
    "     companies and ranks banks, REITs and utilities last - sectors that did\n"
    "     well). Within sectors it is right in 5 of 5 years, but t-stat only\n"
    "     +2.4, much of it from one year (+0.18 in 2017 -> 2018), and +0.018\n"
    "     among profitable companies. Better - not the strong factor of Novy-Marx.\n"
    "  -> QUESTION 3 - leverage: -0.087 -> -0.032, only 37% kept, and its\n"
    "     sector-only IC is -0.101. Most of the 'reversed' result was the bank\n"
    "     effect: Financial Services (high leverage) beat the market in 4 of 5\n"
    "     years. What is left is small and still reversed in 4 of 5 years.\n"
    "  -> Factors that were almost ALL sector: inventory change (sector-only\n"
    "     +0.082, neutral +0.009) and capex growth (+0.067 -> -0.019).\n"
    "  -> Book-to-market goes the other way: sector-only +0.070 (the 'cheap'\n"
    "     sectors - financials, energy, REITs - beat the 'expensive' healthcare),\n"
    "     but within sectors -0.043, right in 1 of 5 years. Inside each sector,\n"
    "     the cheaper stocks did WORSE: value's 'lost decade' is a within-sector\n"
    "     story here, hidden in P2 by a lucky sector tilt.\n"
    "  -> Size is NOT a sector effect: market cap -0.145 -> -0.139 (sector-only\n"
    "     +0.008). The small-cap losers are in every sector.\n"
    "  -> Industry momentum is blank by construction (one value per sector).\n"
    "     Accruals and R&D intensity lose about 40% of their reversal - the\n"
    "     biotech part - and accruals among profitable companies turns slightly\n"
    "     the theory's way (+0.025)."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def label(year: int) -> str:
    return f"{year} -> {year + 1}"


def by_year(values: pd.DataFrame, target: pd.Series, years: pd.Series) -> pd.DataFrame:
    """Spearman correlation of every column with `target`, one per year."""
    with warnings.catch_warnings():
        # A column that is constant inside a year (industry momentum, once
        # ranked within its own sector) has no correlation: shown as "-".
        warnings.simplefilter("ignore")
        return pd.DataFrame({
            year: values.loc[idx].corrwith(target.loc[idx], method="spearman")
            for year, idx in years.groupby(years).groups.items()
        })


def sector_rank(values: pd.DataFrame | pd.Series, table: pd.DataFrame):
    """Percentile rank (0..1] WITHIN each (year, sector) - the neutralization.

    After this, every sector has the same spread of ranks, from near 0 to 1,
    so no sector can crowd the top or the bottom. Ties share a rank, as in P2.
    A group where every value is the same (industry momentum: one number per
    sector) has no ranking at all, so it is left out too - otherwise its tied
    rank, 0.5 + 1/(2n), would depend on the sector's size and fake a signal.
    """
    keys = [table.loc[values.index, YEAR], table.loc[values.index, SECTOR]]
    groups = values.groupby(keys)
    ranks = groups.rank(method="average", pct=True)
    usable = (groups.transform("count") >= MIN_SECTOR) & (groups.transform("nunique") > 1)
    return ranks.where(usable)


# ===========================================================================
# STEP 1 - HOW BIG ARE SECTOR EFFECTS?
# ===========================================================================
def sector_effects(table: pd.DataFrame) -> None:
    banner("STEP 1 - HOW BIG ARE SECTOR EFFECTS?")

    counts = table.groupby([SECTOR, YEAR]).size().unstack()
    print("Companies per sector and report year:\n")
    print(counts.rename(columns=label).to_string())
    print(f"\n  -> Every group is above MIN_SECTOR = {MIN_SECTOR}, so every sector can be\n"
          "     ranked on its own in every year.")

    market = table.groupby(YEAR)[RETURN].median()
    sector_median = table.groupby([SECTOR, YEAR])[RETURN].median().unstack()
    excess = sector_median.sub(market, axis=1)
    excess = excess.loc[excess.mean(axis=1).sort_values(ascending=False).index]
    print("\nEach sector's median next-year return MINUS the year's median stock\n"
          "(percentage points):\n")
    print(excess.rename(columns=label).to_string(float_format=lambda v: f"{v:+.1f}"))

    # Two ways to measure how much sector alone decides the ranking:
    #  - share explained: of the spread in return RANKS within a year, the part
    #    that is just "which sector" (1 - within-sector / total variance)
    #  - perfect sector IC: the Rank IC of a "factor" that knew, in advance,
    #    each sector's median return that year - perfect sector timing. No
    #    real factor can know this; it is the ceiling for a pure sector bet.
    rows = {}
    for year, g in table.groupby(YEAR):
        pct = g[RETURN].rank(pct=True)
        within = pct - pct.groupby(g[SECTOR]).transform("mean")
        hindsight = g[RETURN].groupby(g[SECTOR]).transform("median")
        rows[label(year)] = {
            "share explained": 1 - (within ** 2).sum() / ((pct - pct.mean()) ** 2).sum(),
            "perfect sector IC": hindsight.corr(g[RETURN], method="spearman"),
        }
    effect = pd.DataFrame(rows).T
    print("\nHow much does SECTOR ALONE decide the ranking?\n")
    print(effect.to_string(formatters={"share explained": "{:.1%}".format,
                                       "perfect sector IC": "{:+.3f}".format}))
    print("\n  share explained   - part of the spread in return ranks that is just\n"
          "                      'which sector'\n"
          "  perfect sector IC - Rank IC if you had known each sector's result in\n"
          "                      advance (impossible - a ceiling, not a strategy)")
    if SECTOR_NOTES:
        print(f"\nWhat to notice:\n{SECTOR_NOTES}")

    plot_sector_excess(excess)
    RESULTS.mkdir(exist_ok=True)
    excess.rename(columns=label).to_csv(RESULTS / "sector_excess_return.csv", float_format="%.2f")


def plot_sector_excess(excess: pd.DataFrame) -> None:
    PLOTS.mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(8, 5.5))
    values = excess.to_numpy()
    image = ax.imshow(values, cmap="RdBu", vmin=-30, vmax=30, aspect="auto")
    ax.set_xticks(range(excess.shape[1]), [label(y) for y in excess.columns], rotation=30)
    ax.set_yticks(range(excess.shape[0]), excess.index)
    for i in range(values.shape[0]):
        for j in range(values.shape[1]):
            v = values[i, j]
            ax.text(j, i, f"{v:+.0f}", ha="center", va="center", fontsize=9,
                    color="white" if abs(v) > 20 else "black")
    ax.set_title("Sector median next-year return minus the year's median stock (pp)")
    fig.colorbar(image, ax=ax, fraction=0.04)
    fig.tight_layout()
    path = PLOTS / "sector_excess_return.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 2 - HOW NEUTRALIZATION WORKS: ONE FACTOR, A FEW REAL COMPANIES
# ===========================================================================
EXAMPLE_YEAR = 2018
EXAMPLE_FACTOR = "Leverage"   # total assets / equity; P2's score = -leverage
EXAMPLE_TICKERS = ["JPM", "BAC", "WFC", "AAPL", "MSFT", "GOOGL",
                   "DUK", "NEE", "MRK", "AMGN"]


def show_example(panel: pd.DataFrame, table: pd.DataFrame) -> None:
    banner(f"STEP 2 - HOW NEUTRALIZATION WORKS  ({EXAMPLE_FACTOR}, {EXAMPLE_YEAR})")
    year = table[table[YEAR] == EXAMPLE_YEAR]
    raw = raw_values(panel.loc[year.index], [f for f in FACTORS if f.name == EXAMPLE_FACTOR])

    score = year[EXAMPLE_FACTOR]
    example = pd.DataFrame({
        "Ticker": year["Ticker"],
        "sector": year[SECTOR],
        "leverage": raw[EXAMPLE_FACTOR],
        # Rank of the SCORE (= -leverage), so 1.00 = the least leveraged.
        "market rank": score.rank(pct=True),
        "sector rank": sector_rank(score, table),
        "return %": year[RETURN],
        "sector median %": year[RETURN].groupby(year[SECTOR]).transform("median"),
        "return sector rank": sector_rank(year[RETURN], table),
    })
    shown = example[example["Ticker"].isin(EXAMPLE_TICKERS)].sort_values(["sector", "leverage"])
    print("Leverage = total assets / equity. Score = -leverage (less debt = better),\n"
          "so a rank near 1.00 = among the LEAST leveraged.\n")
    print(shown.to_string(index=False, formatters={
        "leverage": "{:.1f}".format, "market rank": "{:.2f}".format,
        "sector rank": "{:.2f}".format, "return %": "{:+.1f}".format,
        "sector median %": "{:+.1f}".format, "return sector rank": "{:.2f}".format,
    }))

    # Where does each sector sit on the market-wide ranking?
    spread = example.groupby("sector")[["market rank", "sector rank"]].agg(["mean", "min", "max"])
    print("\nEach sector's ranks on this factor - market-wide vs within the sector:\n")
    print(spread.to_string(float_format=lambda v: f"{v:.2f}"))
    print("\n  -> After neutralization every sector covers the same range (near 0 to\n"
          "     1) with a mean of about 0.5: no sector is 'good' or 'bad' as a whole.\n"
          "  -> The RETURN is ranked the same way (last column): each stock is judged\n"
          "     against its own sector's result, so a sector that rose or fell as a\n"
          "     whole no longer counts.")
    if EXAMPLE_NOTES:
        print(f"\nWhat to notice:\n{EXAMPLE_NOTES}")


# ===========================================================================
# STEP 3 - RANK IC BEFORE VS AFTER NEUTRALIZATION, ALL 40 FACTORS
# ===========================================================================
def compare_ic(table: pd.DataFrame, factors: list[Factor]) -> tuple[pd.DataFrame, pd.DataFrame]:
    banner(f"STEP 3 - RANK IC BEFORE VS AFTER NEUTRALIZATION  ({len(factors)} factors)")
    names = [f.name for f in factors]
    scores, years = table[names], table[YEAR]

    # 1. raw IC: P2's number, every stock against the whole market.
    raw_ic = by_year(scores, table[RETURN], years)

    # 2. sector-only IC: replace each stock's score with its SECTOR'S AVERAGE
    #    market-wide rank on the factor. What is left is only the factor's
    #    sector preference - how well does that alone rank the stocks?
    market_rank = scores.groupby(years).rank(pct=True)
    sector_avg = market_rank.groupby([years, table[SECTOR]]).transform("mean")
    sector_ic = by_year(sector_avg, table[RETURN], years)

    # 3. neutral IC: factor AND return both ranked within (year, sector).
    neutral_ic = by_year(sector_rank(scores, table), sector_rank(table[RETURN], table), years)

    # 4. P2's split check, now inside sectors too: profitable companies only,
    #    re-ranked among themselves within each sector.
    inside = table[table["profitable"]]
    neutral_inside = by_year(sector_rank(inside[names], inside),
                             sector_rank(inside[RETURN], inside), inside[YEAR])
    raw_inside = by_year(inside[names], inside[RETURN], inside[YEAR])

    summary = pd.DataFrame({
        "family": [f.family for f in factors],
        "raw IC": raw_ic.mean(axis=1),
        "sector-only": sector_ic.mean(axis=1),
        "neutral IC": neutral_ic.mean(axis=1),
    }, index=names)
    # How much of the raw IC survives. Only shown when the raw IC is big
    # enough for a ratio to mean something.
    summary["kept"] = (summary["neutral IC"] / summary["raw IC"]).where(
        summary["raw IC"].abs() >= 0.03)
    n_years = neutral_ic.notna().sum(axis=1)
    summary["years > 0"] = (neutral_ic > 0).sum(axis=1).astype(str) + "/" + n_years.astype(str)
    summary["t-stat"] = (neutral_ic.mean(axis=1) / neutral_ic.std(axis=1)) * np.sqrt(n_years)
    summary["raw if profitable"] = raw_inside.mean(axis=1)
    summary["neutral if profitable"] = neutral_inside.mean(axis=1)
    summary = summary.sort_values("neutral IC", ascending=False)

    print("Mean Rank IC over the years, three ways:\n")
    print(summary.to_string(formatters={
        "raw IC": "{:+.3f}".format, "sector-only": "{:+.3f}".format,
        "neutral IC": "{:+.3f}".format, "kept": "{:.0%}".format, "t-stat": "{:+.1f}".format,
        "raw if profitable": "{:+.3f}".format, "neutral if profitable": "{:+.3f}".format,
    }, na_rep="-"))
    print(
        "\nHow to read it:\n"
        "  raw IC       - P2's IC: every stock against the whole market\n"
        "  sector-only  - IC from the factor's SECTOR PREFERENCE alone (each stock\n"
        "                 gets its sector's average rank on the factor)\n"
        "  neutral IC   - factor and return both ranked WITHIN each sector: pure\n"
        "                 stock selection\n"
        "  kept         - neutral IC / raw IC (shown when |raw IC| >= 0.03)\n"
        "  years > 0, t-stat - for the NEUTRAL IC\n"
        "  raw / neutral if profitable - the same two ICs, profitable companies only\n"
        "  Raw IC is NOT exactly sector-only + neutral (ranks do not add up), but\n"
        "  the two columns show where the raw number came from."
    )
    if COMPARE_NOTES:
        print(f"\nWhat to notice:\n{COMPARE_NOTES}")

    plot_compare(summary)
    RESULTS.mkdir(exist_ok=True)
    summary.to_csv(RESULTS / "ic_raw_vs_neutral.csv", float_format="%.4f")
    neutral_ic.rename(columns=label).to_csv(RESULTS / "neutral_ic_by_year.csv",
                                            float_format="%.4f")
    return summary, neutral_ic


def plot_compare(summary: pd.DataFrame) -> None:
    order = summary.dropna(subset=["neutral IC"]).sort_values("neutral IC")   # not industry momentum
    y = np.arange(len(order))
    fig, ax = plt.subplots(figsize=(9, 1.5 + 0.28 * len(order)))
    ax.hlines(y, order["raw IC"], order["neutral IC"], color="#bbbbbb", linewidth=2)
    ax.scatter(order["raw IC"], y, color="#bbbbbb", label="raw IC (P2)", zorder=3)
    ax.scatter(order["neutral IC"], y, color="#30638e", label="neutral IC (within sector)",
               zorder=3)
    ax.axvline(0, color="black", linewidth=0.8)
    ax.set_yticks(y, order.index, fontsize=8)
    ax.set_xlabel("mean Rank IC")
    ax.set_title("Rank IC before (grey) and after (blue) sector neutralization")
    ax.legend(loc="lower right")
    fig.tight_layout()
    path = PLOTS / "ic_raw_vs_neutral.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 4 - INSIDE EACH SECTOR: THE THREE QUESTIONS
# ===========================================================================
FOCUS = ["Profitable (yes/no)", "FCF margin", "Altman Z-score", "Return on capital",
         "Gross profitability", "Leverage"]
MIN_SIDE = 15   # the profitable-vs-loss gap needs this many companies on each side


def per_sector_ic(table: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """Rank IC inside ONE sector at a time: one row per (sector, year)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")   # e.g. a sector-year with no loss-makers
        return pd.DataFrame({
            key: g[names].corrwith(g[RETURN], method="spearman")
            for key, g in table.groupby([SECTOR, YEAR])
        }).T


def variants(table: pd.DataFrame, name: str, subsets: dict[str, pd.Series]) -> pd.DataFrame:
    """Raw and neutral IC of one factor on different subsets of companies."""
    rows = {}
    for title, mask in subsets.items():
        sub = table[mask]
        raw = by_year(sub[[name]], sub[RETURN], sub[YEAR]).loc[name]
        neutral = by_year(sector_rank(sub[[name]], sub), sector_rank(sub[RETURN], sub),
                          sub[YEAR]).loc[name]
        rows[title] = {
            "companies/yr": mask.sum() / table[YEAR].nunique(),
            "raw IC": raw.mean(),
            "neutral IC": neutral.mean(),
            "neutral years > 0": f"{(neutral > 0).sum()}/{neutral.notna().sum()}",
        }
    return pd.DataFrame(rows).T


def show_variants(table: pd.DataFrame, name: str, subsets: dict[str, pd.Series]) -> None:
    print(f"\n{name} on different groups of companies:\n")
    print(variants(table, name, subsets).to_string(formatters={
        "companies/yr": "{:.0f}".format, "raw IC": "{:+.3f}".format,
        "neutral IC": "{:+.3f}".format,
    }))


def inside_sectors(table: pd.DataFrame) -> None:
    banner("STEP 4 - INSIDE EACH SECTOR: THE THREE QUESTIONS")
    ic = per_sector_ic(table, FOCUS)
    mean = ic.groupby(level=0).mean()
    right = (ic > 0).groupby(level=0).sum()
    years = ic.notna().groupby(level=0).sum()
    per_year = table.groupby(SECTOR).size() / table[YEAR].nunique()
    # How big is pure noise? The Rank IC of n companies with NO real signal
    # has a standard error of about 1 / sqrt(n); averaged over 5 years,
    # about 1 / sqrt(5n). A sector IC inside +/- 2 s.e. could be luck.
    noise = 1 / np.sqrt(5 * per_year)

    order = mean.sort_values(FOCUS[0], ascending=False).index
    cells = mean.apply(lambda col: [f"{m:+.2f} {r}/{y}" if not np.isnan(m) else "-"
                                    for m, r, y in zip(col, right[col.name], years[col.name])])
    grid = cells.loc[order]
    grid.insert(0, "companies/yr", per_year.loc[order].round().astype(int))
    grid["noise (1 s.e.)"] = noise.loc[order].map("{:.3f}".format)
    print("Rank IC computed inside each sector, mean over the years, then\n"
          "'years right / years':\n")
    print(grid.to_string())
    print("\n  noise - roughly how far a 5-year mean IC can drift from 0 by luck\n"
          "          alone (1 standard error). Small sectors are noisy: treat any\n"
          "          single sector's number with care.")
    plot_sector_ic(mean.loc[order])

    # --- Question 1 -------------------------------------------------------
    print("\n" + "-" * 78)
    print("QUESTION 1 - does 'avoid loss-makers' work inside every sector?")
    print("-" * 78)
    rows = {}
    for sector, g in table.groupby(SECTOR):
        gaps = []
        for _, gy in g.groupby(YEAR):
            won, lost = gy.loc[gy["profitable"], RETURN], gy.loc[~gy["profitable"], RETURN]
            if len(won) >= MIN_SIDE and len(lost) >= MIN_SIDE:
                gaps.append(won.median() - lost.median())
        rows[sector] = {
            "loss-makers": 1 - g["profitable"].mean(),
            "gap (pp)": np.mean(gaps) if gaps else np.nan,
            "years ahead": f"{sum(x > 0 for x in gaps)}/{len(gaps)}" if gaps else "-",
        }
    gap = pd.DataFrame(rows).T.sort_values("gap (pp)", ascending=False)
    print("Median next-year return of PROFITABLE minus LOSS-MAKING companies,\n"
          f"inside each sector (a year counts only with >= {MIN_SIDE} on each side):\n")
    print(gap.to_string(formatters={"loss-makers": "{:.0%}".format,
                                    "gap (pp)": "{:+.1f}".format}, na_rep="-"))
    not_health = table[SECTOR] != "Healthcare"
    for name in ("Profitable (yes/no)", "FCF margin"):
        show_variants(table, name, {
            "all sectors": table[SECTOR].notna(),
            "without Healthcare": not_health,
            "without Healthcare, Energy": not_health & (table[SECTOR] != "Energy"),
        })
    if Q1_NOTES:
        print(f"\nWhat to notice:\n{Q1_NOTES}")

    # --- Question 2 -------------------------------------------------------
    print("\n" + "-" * 78)
    print("QUESTION 2 - gross profitability, done the Novy-Marx way")
    print("-" * 78)
    not_fin = table[SECTOR] != "Financial Services"
    heavy = table[SECTOR].isin(["Financial Services", "Real Estate", "Utilities"])
    show_variants(table, "Gross profitability", {
        "all sectors": table[SECTOR].notna(),
        "without Financials (Novy-Marx)": not_fin,
        "without Financials, Real Estate, Utilities": ~heavy,
        "profitable, without Financials": not_fin & table["profitable"],
    })
    if Q2_NOTES:
        print(f"\nWhat to notice:\n{Q2_NOTES}")

    # --- Question 3 -------------------------------------------------------
    print("\n" + "-" * 78)
    print("QUESTION 3 - where does leverage's leftover reversal come from?")
    print("-" * 78)
    show_variants(table, "Leverage", {
        "all sectors": table[SECTOR].notna(),
        "without Financials": not_fin,
        "profitable only": table["profitable"],
        "loss-makers only": ~table["profitable"],
    })
    # Fifths of the leverage SCORE within each sector: Q5 = least leveraged.
    fifth = np.ceil(sector_rank(table["Leverage"], table) * 5).clip(1, 5)
    excess = table[RETURN] - table.groupby([YEAR, SECTOR])[RETURN].transform("median")
    fifths = pd.DataFrame({
        "loss-makers": (~table["profitable"]).groupby(fifth).mean(),
        "median vs sector (pp)": excess.groupby(fifth).median(),
    })
    fifths.index = [f"Q{int(q)}" + (" most leveraged" if q == 1 else
                                    " least leveraged" if q == 5 else "") for q in fifths.index]
    print("\nFifths of leverage WITHIN each sector (all years pooled):\n")
    print(fifths.to_string(formatters={"loss-makers": "{:.0%}".format,
                                       "median vs sector (pp)": "{:+.1f}".format}))
    if Q3_NOTES:
        print(f"\nWhat to notice:\n{Q3_NOTES}")

    ic.to_csv(RESULTS / "sector_ic_by_year.csv", float_format="%.4f")


def plot_sector_ic(mean: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(9, 5.5))
    values = mean.to_numpy()
    image = ax.imshow(values, cmap="RdBu", vmin=-0.25, vmax=0.25, aspect="auto")
    ax.set_xticks(range(mean.shape[1]), mean.columns, rotation=25, ha="right")
    ax.set_yticks(range(mean.shape[0]), mean.index)
    for i in range(values.shape[0]):
        for j in range(values.shape[1]):
            v = values[i, j]
            ax.text(j, i, "-" if np.isnan(v) else f"{v:+.2f}", ha="center", va="center",
                    fontsize=9, color="white" if abs(v) > 0.17 else "black")
    ax.set_title("Rank IC inside each sector (mean over years; blue = theory right)")
    fig.colorbar(image, ax=ax, fraction=0.04)
    fig.tight_layout()
    path = PLOTS / "sector_ic.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 5 - QUINTILE RETURNS WITHIN SECTORS
# ===========================================================================
MIN_STOCKS = 100   # as in P2: fewer values than this in a year -> skip that year
MIN_GROUP = 30     # as in P2: a fifth with fewer companies is left blank
SHOWCASE = ["ROA", "FCF margin", "Altman Z-score", "Return on capital", "Share issuance",
            "Book-to-market", "Leverage", "Market cap"]


def quintile_medians(table: pd.DataFrame, names: list[str], neutral: bool) -> pd.DataFrame:
    """Median return of each fifth, one row per (factor, year), columns 1..5.

    neutral=False is P2: fifths of the whole market, return minus the year's
    median stock. neutral=True: fifths WITHIN each sector, return minus the
    stock's own SECTOR median - so a fifth is judged against its peers.
    """
    out = {}
    for year, g in table.groupby(YEAR):
        if neutral:
            pct = sector_rank(g[names], g)
            excess = g[RETURN] - g.groupby(SECTOR)[RETURN].transform("median")
        else:
            pct = g[names].rank(method="average", pct=True)
            excess = g[RETURN] - g[RETURN].median()
        for name in names:
            d = pd.DataFrame({"pct": pct[name], "excess": excess}).dropna()
            if len(d) < MIN_STOCKS:
                continue
            fifth = np.ceil(d["pct"] * 5).clip(1, 5).astype(int)
            groups = d.groupby(fifth)["excess"]
            out[(name, year)] = (groups.median().where(groups.size() >= MIN_GROUP)
                                 .reindex(range(1, 6)))
    return pd.DataFrame(out).T


def quintiles(table: pd.DataFrame, ic_summary: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 5 - QUINTILE RETURNS WITHIN SECTORS")
    # A yes/no factor has two values and cannot be cut into five (as in P2).
    names = [n for n in ic_summary.index if table[n].nunique() > 5]
    raw = quintile_medians(table, names, neutral=False)
    neutral = quintile_medians(table, names, neutral=True)
    spread = (neutral[5] - neutral[1]).unstack()

    summary = pd.DataFrame({f"Q{i}": neutral[i].unstack().mean(axis=1) for i in range(1, 6)})
    summary.insert(0, "raw Q5-Q1", (raw[5] - raw[1]).unstack().mean(axis=1))
    summary["Q5-Q1"] = spread.mean(axis=1)
    summary["bottom gap"] = summary["Q3"] - summary["Q1"]
    summary["top gap"] = summary["Q5"] - summary["Q3"]
    summary["years > 0"] = ((spread > 0).sum(axis=1).astype(str) + "/"
                            + spread.notna().sum(axis=1).astype(str))
    summary["steps up"] = (neutral.diff(axis=1).iloc[:, 1:].gt(0).sum(axis=1)
                           .unstack().mean(axis=1))
    summary = summary.sort_values("Q5-Q1", ascending=False)

    print("Fifths cut WITHIN each sector; each fifth's median return MINUS its\n"
          "sector's median, in percentage points, averaged over the years.\n"
          "'raw Q5-Q1' is P2's market-wide spread, for comparison.\n")
    points = "{:+.1f}".format
    print(summary.to_string(formatters={
        **{c: points for c in ["raw Q5-Q1", "Q1", "Q2", "Q3", "Q4", "Q5", "Q5-Q1",
                               "bottom gap", "top gap"]},
        "steps up": "{:.1f}".format,
    }, na_rep="-"))

    strong = summary[summary["Q5-Q1"] > 10]
    lopsided = strong[strong["bottom gap"] > strong["top gap"]]
    print(f"\n  -> {len(lopsided)} of the {len(strong)} factors with a within-sector spread above\n"
          "     10 points get MORE of it from the bottom fifth than from the top.")
    if QUINTILE_NOTES:
        print(f"\nWhat to notice:\n{QUINTILE_NOTES}")

    plot_quintiles(summary, raw)
    summary.to_csv(RESULTS / "quintiles_neutral.csv", float_format="%.2f")
    return summary


def plot_quintiles(summary: pd.DataFrame, raw: pd.DataFrame) -> None:
    raw_mean = pd.DataFrame({i: raw[i].unstack().mean(axis=1) for i in range(1, 6)})
    shown = [f for f in SHOWCASE if f in summary.index]
    fig, axes = plt.subplots(2, 4, figsize=(16, 7), sharey=True)
    x = np.arange(1, 6)
    for ax, factor in zip(axes.flat, shown):
        ax.bar(x - 0.2, raw_mean.loc[factor], width=0.4, color="#bbbbbb", label="market-wide (P2)")
        ax.bar(x + 0.2, summary.loc[factor, ["Q1", "Q2", "Q3", "Q4", "Q5"]], width=0.4,
               color="#30638e", label="within sector")
        ax.axhline(0, color="black", linewidth=0.8)
        ax.set_title(f"{factor}\nwithin-sector Q5-Q1 {summary.loc[factor, 'Q5-Q1']:+.1f} pp",
                     fontsize=10)
        ax.set_xticks(x, ["Q1\nworst", "Q2", "Q3", "Q4", "Q5\nbest"], fontsize=8)
    axes[0, 0].legend(fontsize=8)
    for ax in axes[:, 0]:
        ax.set_ylabel("median return vs benchmark (pp)")
    fig.suptitle("Median next-year return by fifth: market-wide (grey) vs within sector (blue)")
    fig.tight_layout()
    path = PLOTS / "quintiles_neutral.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


# ===========================================================================
# STEP 6 - THE STORY MAP AGAIN, AND THE P4 CANDIDATES
# ===========================================================================
CLUSTER_DISTANCE = 0.6   # as in P2: join factors whose average |corr| is >= 0.4


def story_map(table: pd.DataFrame, ic_summary: pd.DataFrame,
              neutral_ic: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 6 - THE STORY MAP AGAIN, AND THE P4 CANDIDATES")
    names = [n for n in ic_summary.index if neutral_ic.loc[n].notna().any()]

    # Correlation between NEUTRAL scores, within each year, then averaged -
    # P2's method, on within-sector ranks. Two factors that only looked alike
    # because both lean on the same sectors now separate.
    ranks = sector_rank(table[names], table)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        corr = pd.DataFrame(np.nanmean(np.stack([
            g.corr(method="spearman").to_numpy() for _, g in ranks.groupby(table[YEAR])
        ]), axis=0), index=names, columns=names)

    distance = np.nan_to_num(1 - corr.abs().to_numpy(), nan=1.0)
    np.fill_diagonal(distance, 0)
    tree = linkage(squareform(distance, checks=False), method="average")
    cluster = pd.Series(fcluster(tree, t=CLUSTER_DISTANCE, criterion="distance"), index=names)
    sizes = cluster.value_counts()
    cluster = cluster.map({old: new for new, old in enumerate(sizes.index, start=1)})

    ic = neutral_ic.loc[names]
    groups = pd.DataFrame({
        "cluster": cluster,
        "neutral IC": ic.mean(axis=1),
        "ICIR": ic.mean(axis=1) / ic.std(axis=1),
        "years": ic.notna().sum(axis=1),
        "neutral if profitable": ic_summary.loc[names, "neutral if profitable"],
        "kept": ic_summary.loc[names, "kept"],
    })
    groups["|ICIR|"] = groups["ICIR"].abs()
    groups = groups.sort_values(["cluster", "|ICIR|"], ascending=[True, False])
    print(f"Clusters of NEUTRAL factor scores (average |rank corr| >= "
          f"{1 - CLUSTER_DISTANCE:.1f}; cluster 1 = the biggest):\n")
    print(groups.drop(columns="|ICIR|").to_string(formatters={
        "cluster": "{:.0f}".format, "neutral IC": "{:+.3f}".format, "ICIR": "{:+.2f}".format,
        "years": "{:.0f}".format, "neutral if profitable": "{:+.3f}".format,
        "kept": "{:.0%}".format,
    }, na_rep="-"))

    # P2's two rules, now on NEUTRAL numbers:
    #  1. one representative per cluster: the largest |ICIR|, preferring
    #     factors tested in all 5 years; only if |ICIR| >= 1.0
    #  2. any factor whose neutral IC among profitable companies is >= +0.05
    ranked = groups.assign(full=groups["years"] == groups["years"].max())
    ranked = ranked.sort_values(["cluster", "full", "|ICIR|"], ascending=[True, False, False])
    representatives = ranked.groupby("cluster").head(1)
    representatives = representatives[representatives["|ICIR|"] >= 1.0]
    extras = groups[(groups["neutral if profitable"] >= 0.05)
                    & ~groups.index.isin(representatives.index)]
    print("\nP4 CANDIDATES (neutral numbers)\n"
          "  rule 1 - one representative per cluster (|ICIR| >= 1.0):")
    for factor, row in representatives.iterrows():
        sign = "theory right" if row["ICIR"] > 0 else "REVERSED"
        print(f"    cluster {row['cluster']:>2}: {factor:<22} neutral ICIR {row['ICIR']:+.2f}, "
              f"{row['years']:.0f} years - {sign}")
    print("  rule 2 - works inside the profitable group (neutral if profitable >= +0.05):")
    for factor, row in extras.iterrows():
        print(f"    cluster {int(row['cluster']):>2}: {factor:<22} neutral if profitable "
              f"{row['neutral if profitable']:+.3f}")
    if STORY_NOTES:
        print(f"\nWhat to notice:\n{STORY_NOTES}")

    groups.drop(columns="|ICIR|").to_csv(RESULTS / "story_map_neutral.csv", float_format="%.3f")
    return groups


# ===========================================================================
# STEP 7 - WINSORIZING AND STANDARDIZING: WHY RANK IC DID NOT NEED THEM
# ===========================================================================
PAIR = ["FCF margin", "Altman Z-score"]   # P2's most promising pair for P4
WINSOR = (0.01, 0.99)                     # clip each year at its 1st and 99th percentile


def per_year(values: pd.DataFrame, years: pd.Series, how: str) -> pd.DataFrame:
    """Turn each factor into a comparable number, separately in every year."""
    g = values.groupby(years)
    if how == "z-score":                  # (x - mean) / std
        return (values - g.transform("mean")) / g.transform("std")
    if how == "winsorize + z-score":      # clip the tails first, then z-score
        low, high = g.transform(lambda x: x.quantile(WINSOR[0])), g.transform(
            lambda x: x.quantile(WINSOR[1]))
        return per_year(values.clip(low, high, axis=0), years, "z-score")
    if how == "rank":                     # percentile rank 0..1
        return g.rank(pct=True)
    raise ValueError(how)


def preprocessing(panel: pd.DataFrame, table: pd.DataFrame) -> None:
    banner("STEP 7 - WINSORIZING AND STANDARDIZING: WHY RANK IC DID NOT NEED THEM")
    years = table[YEAR]
    scores = table[PAIR]

    # (a) How extreme are the raw values?
    raw = raw_values(panel, [f for f in FACTORS if f.name in PAIR])
    z = per_year(scores, years, "z-score")
    extremes = pd.DataFrame({
        "1%": raw.quantile(0.01), "median": raw.median(), "99%": raw.quantile(0.99),
        "min": raw.min(), "max": raw.max(),
        "largest |z|": z.abs().max(),
        "|z| > 3": (z.abs() > 3).mean(),
    })
    print("(a) Raw values of the two factors (FCF margin as a fraction: 0.05 = 5%):\n")
    print(extremes.to_string(formatters={
        **{c: "{:,.2f}".format for c in ["1%", "median", "99%", "min", "max"]},
        "largest |z|": "{:.0f}".format, "|z| > 3": "{:.2%}".format,
    }))

    # (b) Rank IC does not care: any transform that keeps the ORDER of the
    #     stocks gives exactly the same ranks, so exactly the same Rank IC.
    print(f"\n(b) Mean Rank IC of {PAIR[0]} after each kind of preprocessing:\n")
    for how in ["none", "z-score", "winsorize + z-score", "rank"]:
        values = scores[[PAIR[0]]] if how == "none" else per_year(scores[[PAIR[0]]], years, how)
        ic = by_year(values, table[RETURN], years).loc[PAIR[0]].mean()
        print(f"    {how:<22} {ic:+.4f}")

    # (c) But COMBINING factors is different: adding two numbers uses their
    #     SIZES, not just their order. Equal-weight average of the two, built
    #     four ways, on the same companies (both factors present).
    both = scores.dropna().index
    rows = {}
    for how in ["z-score", "winsorize + z-score", "rank", "within-sector rank"]:
        if how == "within-sector rank":
            parts = sector_rank(scores.loc[both], table)
        else:
            parts = per_year(scores.loc[both], years.loc[both], how)
        combo = parts.mean(axis=1).rename("combo")
        ic = by_year(combo.to_frame(), table.loc[both, RETURN], years.loc[both]).loc["combo"]
        if how == "within-sector rank":
            ic = by_year(combo.to_frame(), sector_rank(table.loc[both, RETURN], table.loc[both]),
                         years.loc[both]).loc["combo"]
        rows[how] = {
            "combo IC": ic.mean(),
            "years > 0": f"{(ic > 0).sum()}/{ic.notna().sum()}",
            f"corr w/ {PAIR[0]}": combo.corr(scores.loc[both, PAIR[0]], method="spearman"),
            f"corr w/ {PAIR[1]}": combo.corr(scores.loc[both, PAIR[1]], method="spearman"),
        }
    sub = table.loc[both]
    alone_raw = by_year(sub[PAIR], sub[RETURN], sub[YEAR]).mean(axis=1)
    alone_neutral = by_year(sector_rank(sub[PAIR], sub), sector_rank(sub[RETURN], sub),
                            sub[YEAR]).mean(axis=1)
    print(f"\n(c) Equal-weight combination of {PAIR[0]} + {PAIR[1]}, "
          f"{len(both) / years.nunique():.0f} companies/yr:\n")
    print(pd.DataFrame(rows).T.to_string(formatters={
        "combo IC": "{:+.3f}".format,
        f"corr w/ {PAIR[0]}": "{:+.2f}".format, f"corr w/ {PAIR[1]}": "{:+.2f}".format,
    }))
    print(f"\n    Each factor ALONE, on the same companies:\n"
          f"      market-wide IC  {PAIR[0]} {alone_raw[PAIR[0]]:+.3f}, "
          f"{PAIR[1]} {alone_raw[PAIR[1]]:+.3f}   (compare with the first three rows)\n"
          f"      within-sector   {PAIR[0]} {alone_neutral[PAIR[0]]:+.3f}, "
          f"{PAIR[1]} {alone_neutral[PAIR[1]]:+.3f}   (compare with the last row, whose\n"
          "                      IC ranks returns within sectors too)\n"
          "    corr w/ - rank correlation of the combination with each part: a\n"
          "              balanced mix is close to both; ~1.0 with one part means\n"
          "              that part has taken over")
    if PREP_NOTES:
        print(f"\nWhat to notice:\n{PREP_NOTES}")


def main() -> None:
    panel = load_panel()
    profitable = (panel["Net Income"] > 0).rename("profitable")
    table = pd.concat([panel[["Ticker", YEAR, SECTOR, RETURN]], profitable,
                       factor_scores(panel, FACTORS)], axis=1)

    sector_effects(table)
    show_example(panel, table)
    summary, neutral_ic = compare_ic(table, FACTORS)
    inside_sectors(table)
    quintiles(table, summary)
    story_map(table, summary, neutral_ic)
    preprocessing(panel, table)


if __name__ == "__main__":
    main()
