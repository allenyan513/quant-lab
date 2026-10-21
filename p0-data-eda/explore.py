"""
explore.py  (P0 - the data, and why v4's method was flawed)
===============================================================
Before any model: load all five years and look at what changes from one year
to the next. Run it with:

    python explore.py

    STEP 1  Load the five yearly files and stack them into one table
    STEP 2  The market's mood: how many stocks rose, year by year
    STEP 3  Sectors take turns
    STEP 4  The same companies, every year
    STEP 5  Does any ratio predict the price in EVERY year?
    STEP 6  Data-quality notes

v4 trained and tested on ONE year (2018 reports -> 2019 prices) with a random
split, and scored ROC-AUC 0.76. This step shows, with data, why that number
cannot be trusted - and what to do instead (P1-P5).
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from stock_data import (
    CORE_FEATURES,
    RETURN,
    SECTOR,
    TARGET,
    YEAR,
    YEARS,
    load_panel,
    load_year,
)

HERE = Path(__file__).resolve().parent
PLOTS = HERE / "plots"

# The S&P 500's price change in each PREDICTED year, for context.
# (Report year 2014 -> prices during 2015, and so on.)
SP500_NEXT_YEAR = {2014: -0.7, 2015: 9.5, 2016: 19.4, 2017: -6.2, 2018: 28.9}


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def label(year: int) -> str:
    """'2017 -> 2018': report year -> the year whose price change we predict."""
    return f"{year} -> {year + 1}"


# ===========================================================================
# STEP 1 - LOAD
# ===========================================================================
def load() -> pd.DataFrame:
    banner("STEP 1 - LOAD THE FIVE YEARLY FILES")
    for year in YEARS:
        raw = load_year(year)
        print(f"  {year}_Financial_Data.csv : {raw.shape[0]:>5} companies x "
              f"{raw.shape[1]} columns   (price change measured in {year + 1})")

    panel = load_panel(clean=True)
    print(f"\nAfter v1's cleaning rule in each year (>= 15 of the core 20 ratios,")
    print(f"no exact duplicates): {len(panel)} rows = (company, year) pairs.")
    print(panel.groupby(YEAR).size().rename("companies").to_string())

    agrees = ((panel[RETURN] > 0).astype(int) == panel[TARGET]).mean()
    print(f"\n'{TARGET}' agrees with '{RETURN} > 0' in {agrees:.2%} of rows.")
    print(
        "\n  -> Each file has the same 224 columns; only the name of the price\n"
        f"     column changes ('2015 PRICE VAR [%]', ...). We call it '{RETURN}'\n"
        f"     and add a '{YEAR}' column, so the five files become ONE table with\n"
        "     one row per company per year - what statisticians call a PANEL."
    )
    return panel


# ===========================================================================
# STEP 2 - THE MARKET'S MOOD
# ===========================================================================
def market_regime(panel: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 2 - THE MARKET'S MOOD, YEAR BY YEAR")
    by_year = panel.groupby(YEAR).agg(
        companies=(TARGET, "size"),
        share_up=(TARGET, "mean"),
        median_return=(RETURN, "median"),
    )
    by_year["S&P 500"] = pd.Series(SP500_NEXT_YEAR)
    by_year.index = [label(y) for y in by_year.index]
    print(by_year.to_string(formatters={
        "share_up": "{:.0%}".format,
        "median_return": "{:+.1f}%".format,
        "S&P 500": "{:+.1f}%".format,
    }))
    low, high = by_year["share_up"].min(), by_year["share_up"].max()
    print(
        f"\n  -> The share of stocks that rose swings from {low:.0%} to {high:.0%}.\n"
        "     That swing is the WHOLE MARKET moving (bull years, the 2018 sell-off),\n"
        "     not anything written in one company's annual report.\n"
        "  -> v4 only ever saw 2018 -> 2019, a year when most stocks rose. A model\n"
        "     trained in a good year learns 'say UP' - and is wrong in a bad one.\n"
        "     Predicting the market's direction from company reports is the part\n"
        "     of this problem we should NOT expect to solve."
    )

    PLOTS.mkdir(exist_ok=True)
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.5))
    axes[0].bar(by_year.index, by_year["share_up"], color="#30638e")
    axes[0].axhline(0.5, color="black", linestyle="--", linewidth=1)
    for x, v in enumerate(by_year["share_up"]):
        axes[0].text(x, v + 0.01, f"{v:.0%}", ha="center")
    axes[0].set_ylim(0, 1)
    axes[0].set_title("Share of stocks that rose (report year -> price year)")
    colours = ["#00798c" if v > 0 else "#d1495b" for v in by_year["median_return"]]
    axes[1].bar(by_year.index, by_year["median_return"], color=colours)
    axes[1].axhline(0, color="black", linewidth=1)
    for x, v in enumerate(by_year["median_return"]):
        axes[1].text(x, v + (1 if v >= 0 else -1), f"{v:+.1f}%", ha="center",
                     va="bottom" if v >= 0 else "top")
    axes[1].set_ylim(by_year["median_return"].min() - 6, by_year["median_return"].max() + 6)
    axes[1].set_title("Median stock's price change")
    fig.tight_layout()
    fig.savefig(PLOTS / "01_market_regime.png", dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {PLOTS / '01_market_regime.png'}")
    return by_year


# ===========================================================================
# STEP 3 - SECTORS TAKE TURNS
# ===========================================================================
def sectors_by_year(panel: pd.DataFrame) -> None:
    banner("STEP 3 - SECTORS TAKE TURNS")
    table = panel.pivot_table(index=SECTOR, columns=YEAR, values=TARGET)
    table.columns = [label(y) for y in table.columns]
    print("Share of stocks that rose, by sector and year:\n")
    print(table.to_string(float_format=lambda v: f"{v:.0%}"))

    ranks = table.rank(ascending=False)
    print("\nRank of each sector within its year (1 = best):\n")
    print(ranks.astype(int).to_string())
    print(
        "\n  -> Energy is LAST in four of the five years - but in 2015 -> 2016, the\n"
        "     oil-price rebound, 79% of energy stocks rose. Healthcare is last in\n"
        "     2015 -> 2016 and 3rd in 2017 -> 2018. Sectors take turns.\n"
        "  -> v4's 'sector only' rule (ROC-AUC 0.66) used each sector's UP-rate\n"
        "     from the SAME year it was tested on. Carried into a new year, last\n"
        "     year's sector table can point the wrong way."
    )

    fig, ax = plt.subplots(figsize=(9, 6))
    image = ax.imshow(table.values, cmap="RdBu", vmin=0, vmax=1, aspect="auto")
    ax.set_xticks(range(table.shape[1]), table.columns)
    ax.set_yticks(range(table.shape[0]), table.index)
    for i in range(table.shape[0]):
        for j in range(table.shape[1]):
            v = table.iat[i, j]
            ax.text(j, i, f"{v:.0%}", ha="center", va="center",
                    color="white" if abs(v - 0.5) > 0.3 else "black", fontsize=9)
    ax.set_title("Share of stocks that rose, by sector and year")
    fig.colorbar(image, ax=ax, fraction=0.046)
    fig.tight_layout()
    fig.savefig(PLOTS / "02_sector_by_year.png", dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {PLOTS / '02_sector_by_year.png'}")


# ===========================================================================
# STEP 4 - THE SAME COMPANIES, EVERY YEAR
# ===========================================================================
def same_companies(panel: pd.DataFrame) -> None:
    banner("STEP 4 - THE SAME COMPANIES, EVERY YEAR")
    years_per_company = panel.groupby("Ticker")[YEAR].nunique()
    print("How many of the five years each company appears in:")
    print(years_per_company.value_counts().sort_index().rename("companies").to_string())

    # How similar is a company to ITSELF one year later? Spearman = correlation
    # of ranks, so a few giant values cannot dominate it.
    wide = panel.set_index(["Ticker", YEAR])
    rows = {}
    for column in CORE_FEATURES + [RETURN]:
        by_year = wide[column].unstack()
        rows[column] = np.mean([by_year[y].corr(by_year[y + 1], method="spearman")
                                for y in YEARS[:-1]])
    persistence = pd.Series(rows).sort_values(ascending=False)
    print("\nRank correlation of each column with ITSELF one year later")
    print("(same company, averaged over the four pairs of years):\n")
    print(persistence.to_string(float_format=lambda v: f"{v:+.2f}"))
    print(
        f"\n  -> A company's ratios barely change from one year to the next\n"
        f"     (revenue {persistence['Revenue']:+.2f}, gross margin "
        f"{persistence['grossProfitMargin']:+.2f}). Its stock return\n"
        f"     does: {persistence[RETURN]:+.2f} - last year's winners are not this year's.\n"
        "  -> So if we pool all years and split at RANDOM, the test set is full of\n"
        "     companies whose near-identical twin (same company, another year) is\n"
        "     in the training set - and the training set contains the test YEAR,\n"
        "     with its market mood. Both make the test too easy.\n"
        "  -> The honest test mimics real use: train on the past, test on a later\n"
        "     year the model has never seen. That is P1."
    )

    fig, ax = plt.subplots(figsize=(9, 7))
    colours = ["#d1495b" if c == RETURN else "#30638e" for c in persistence.index]
    ax.barh(persistence.index[::-1], persistence.values[::-1], color=colours[::-1])
    ax.axvline(0, color="black", linewidth=1)
    ax.set_xlim(-0.2, 1)
    ax.set_xlabel("rank correlation with the same company one year later")
    ax.set_title("Ratios persist; returns do not (red = next-year return)")
    fig.tight_layout()
    fig.savefig(PLOTS / "03_persistence.png", dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {PLOTS / '03_persistence.png'}")


# ===========================================================================
# STEP 5 - DOES ANY RATIO PREDICT THE PRICE IN EVERY YEAR?
# ===========================================================================
def quintile_spread(group: pd.DataFrame, column: str, target: str) -> float:
    """Share of `target` in the top 20% of `column` minus the bottom 20%."""
    low, high = group[column].quantile([0.2, 0.8])
    return (group.loc[group[column] >= high, target].mean()
            - group.loc[group[column] <= low, target].mean())


def signal_by_year(panel: pd.DataFrame) -> None:
    banner("STEP 5 - DOES ANY RATIO PREDICT THE PRICE IN EVERY YEAR?")
    # A second way to ask the question: did the stock beat the MEDIAN stock of
    # its own year? By construction, half the stocks do, every year - so the
    # market's mood is taken out, and only "better or worse than the rest" is left.
    median = panel.groupby(YEAR)[RETURN].transform("median")
    panel = panel.assign(beat_median=(panel[RETURN] > median).astype(int))
    print("Two questions, for each ratio and year: how much more often did the")
    print("top 20% of companies on that ratio ... than the bottom 20%?")
    print("   (a) ... RISE                     (target = Class)")
    print("   (b) ... BEAT THAT YEAR'S MEDIAN  (target = beat_median)\n")

    tables = {}
    for name, target in [("(a) rise", TARGET), ("(b) beat the median", "beat_median")]:
        table = pd.DataFrame({
            label(year): {c: quintile_spread(g, c, target) for c in CORE_FEATURES}
            for year, g in panel.groupby(YEAR)
        })
        table["same sign all 5 years"] = np.sign(table).nunique(axis=1) == 1
        tables[name] = table
        print(f"{name}, in percentage points:\n")
        print(table.to_string(formatters={
            **{c: (lambda v: f"{v * 100:+4.0f}") for c in table.columns[:-1]},
            "same sign all 5 years": lambda v: "yes" if v else "",
        }))
        print()

    stable = tables["(b) beat the median"]
    keepers = stable.index[stable["same sign all 5 years"]].tolist()
    quality = ["netProfitMargin", "Earnings Yield", "Revenue"]
    a, b = tables["(a) rise"], tables["(b) beat the median"]
    bear = label(2017)
    print(
        f"  -> The same few ratios lead under both questions: {', '.join(keepers)}\n"
        "     keep the same direction in all five years under (b). Profitable,\n"
        "     cheaply valued (high earnings yield), larger companies do better.\n"
        f"  -> The difference is the {bear} column - the year most stocks fell.\n"
        "     Under (a) those ratios' spreads drop to "
        + ", ".join(f"{a.loc[c, bear] * 100:+.0f}" for c in quality) + " points\n"
        "     (net margin, earnings yield, revenue): when nearly everything falls,\n"
        "     good and bad companies fall alike. Under (b) they stay at "
        + ", ".join(f"{b.loc[c, bear] * 100:+.0f}" for c in quality) + ".\n"
        "     'Beat the median' keeps the signal even in a bad year, because it\n"
        "     takes the market's mood out of the question. That is why P2\n"
        "     changes the question."
    )

    fig, axes = plt.subplots(1, 2, figsize=(16, 8), sharey=True)
    for ax, (name, table) in zip(axes, tables.items()):
        values = table.iloc[:, :-1]
        image = ax.imshow(values.values, cmap="RdBu", vmin=-0.4, vmax=0.4, aspect="auto")
        ax.set_xticks(range(values.shape[1]), values.columns, rotation=30)
        ax.set_yticks(range(values.shape[0]), values.index)
        for i in range(values.shape[0]):
            for j in range(values.shape[1]):
                v = values.iat[i, j]
                ax.text(j, i, f"{v * 100:+.0f}", ha="center", va="center", fontsize=8,
                        color="white" if abs(v) > 0.25 else "black")
        ax.set_title(f"{name}: top 20% minus bottom 20% (points)")
    fig.colorbar(image, ax=axes, fraction=0.03)
    fig.savefig(PLOTS / "04_signal_by_year.png", dpi=120, bbox_inches="tight")
    plt.close(fig)
    print(f"\nSaved chart -> {PLOTS / '04_signal_by_year.png'}")


# ===========================================================================
# STEP 6 - DATA-QUALITY NOTES
# ===========================================================================
def data_quality(panel: pd.DataFrame) -> None:
    banner("STEP 6 - DATA-QUALITY NOTES")
    for limit in (500, 1000, 10000):
        print(f"Rows with a next-year price change above +{limit:,}%: "
              f"{(panel[RETURN] > limit).sum()}")
    print("\nThe five largest:")
    print(panel.nlargest(5, RETURN)[["Ticker", YEAR, SECTOR, RETURN]]
          .to_string(index=False, formatters={RETURN: "{:+,.0f}%".format}))
    print(
        "\n  -> +2,400,000% is not a real return. Values like these are DATA\n"
        "     ERRORS - most likely a stock split or a reused ticker that the data\n"
        "     provider did not adjust for. They are rare, but a single one would\n"
        "     wreck an AVERAGE return. Our targets (rose? beat the median?) only\n"
        "     need the sign or the rank, so they are unaffected, and when we\n"
        "     judge a portfolio (P5) we will use the median.\n"
        "\nThree things the data cannot show, but that matter:\n"
        "  1. SURVIVORSHIP: a company that went bankrupt or was delisted during\n"
        "     the next year may have no 'next-year price' and so be missing.\n"
        "     Those were mostly losers, so the data is a little too rosy.\n"
        "  2. TIMING: the price change runs over the whole next calendar year,\n"
        "     but annual reports are published a few weeks into it (Feb-Mar).\n"
        "     A real investor could not have traded on 1 January.\n"
        "  3. ONE MARKET, FIVE YEARS: five years means only five 'market moods'.\n"
        "     Any conclusion about years is based on five data points."
    )


def main() -> None:
    panel = load()
    market_regime(panel)
    sectors_by_year(panel)
    same_companies(panel)
    signal_by_year(panel)
    data_quality(panel)
    banner("DONE - next: P1 (random split vs time split)")


if __name__ == "__main__":
    main()
