"""
compare_splits.py  (P1 - how you split decides what your score means)
=====================================================================
The same model (v4's RandomForest), the same features, the same target
("did the stock rise next year?"). Only the train/test split changes:

    python compare_splits.py

    STEP 1  A: v4's method - one year (2018), random 80/20 split
    STEP 2  B: all five years pooled, random 80/20 split
    STEP 3  C: walk-forward - train on the past, test on the next year
    STEP 4  Same test year, two methods: how much did the random split leak?
    STEP 5  The model's sense of "how many stocks will rise"
    STEP 6  What to measure from now on

Two metrics per test year:
    ROC-AUC  - does the model rank risers above fallers? (0.5 = coin flip)
    Rank IC  - Spearman correlation between the model's score and the actual
               next-year return. The quant industry's standard measure of a
               stock-selection signal; we will use it from P2 onwards.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from model import INPUT_COLUMNS, RANDOM_STATE, build_model
from scipy.stats import spearmanr
from sklearn.metrics import accuracy_score, roc_auc_score
from sklearn.model_selection import GroupShuffleSplit, train_test_split
from stock_data import RETURN, TARGET, YEAR, YEARS, load_panel

HERE = Path(__file__).resolve().parent
PLOTS = HERE / "plots"
TEST_YEARS = YEARS[1:]  # walk-forward needs at least one earlier year to train on

# Printing helpers: whole numbers for counts, 3 decimals for scores.
FORMATS = {
    "companies": "{:.0f}".format,
    "roc_auc": "{:.3f}".format,
    "rank_ic": "{:+.3f}".format,
}


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def label(year: int) -> str:
    return f"{year} -> {year + 1}"


def score_by_year(
    panel: pd.DataFrame, test_index: pd.Index, p_up: np.ndarray
) -> pd.DataFrame:
    """ROC-AUC, Rank IC, accuracy and predicted-vs-actual UP share, per test year."""
    scored = panel.loc[test_index, [YEAR, TARGET, RETURN]].assign(p_up=p_up)
    rows = {}
    for year, g in scored.groupby(YEAR):
        majority = max(g[TARGET].mean(), 1 - g[TARGET].mean())
        rows[year] = {
            "companies": len(g),
            "roc_auc": roc_auc_score(g[TARGET], g["p_up"]),
            "rank_ic": spearmanr(g["p_up"], g[RETURN]).statistic,
            "accuracy": accuracy_score(g[TARGET], g["p_up"] > 0.5),
            "majority_guess": majority,
            "predicted_up_share": g["p_up"].mean(),
            "actual_up_share": g[TARGET].mean(),
        }
    return pd.DataFrame(rows).T


def fit_predict(panel: pd.DataFrame, train_index, test_index) -> np.ndarray:
    model = build_model().fit(
        panel.loc[train_index, INPUT_COLUMNS], panel.loc[train_index, TARGET]
    )
    return model.predict_proba(panel.loc[test_index, INPUT_COLUMNS])[:, 1]


# ===========================================================================
# STEP 1 - A: v4's method
# ===========================================================================
def split_a(panel: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 1 - A: v4's METHOD (2018 only, random 80/20)")
    one_year = panel.index[panel[YEAR] == 2018]
    train, test = train_test_split(
        one_year,
        test_size=0.2,
        random_state=RANDOM_STATE,
        stratify=panel.loc[one_year, TARGET],
    )
    result = score_by_year(panel, test, fit_predict(panel, train, test))
    print(result[["companies", "roc_auc", "rank_ic"]].to_string(formatters=FORMATS))
    print(
        f"\n  -> ROC-AUC {result['roc_auc'].iloc[0]:.3f}, exactly v4's number. That is our\n"
        "     starting point. The question for P1: how much of it is real?"
    )
    return result


# ===========================================================================
# STEP 2 - B: pooled, random
# ===========================================================================
def split_b(panel: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 2 - B: ALL FIVE YEARS POOLED, RANDOM 80/20")
    train, test = train_test_split(
        panel.index, test_size=0.2, random_state=RANDOM_STATE, stratify=panel[TARGET]
    )
    p_up = fit_predict(panel, train, test)
    pooled_auc = roc_auc_score(panel.loc[test, TARGET], p_up)
    result = score_by_year(panel, test, p_up)
    print(f"ROC-AUC over the whole pooled test set: {pooled_auc:.3f}\n")
    print("The same test set, scored ONE YEAR AT A TIME:\n")
    print(
        result[["companies", "roc_auc", "rank_ic"]]
        .rename(index=label)
        .to_string(formatters=FORMATS)
    )

    # Is the leak coming from "twins" - the same company in another year?
    # Split by company instead: every company is wholly in train OR in test.
    groups = panel["Ticker"]
    train_g, test_g = next(
        GroupShuffleSplit(n_splits=1, test_size=0.2, random_state=RANDOM_STATE).split(
            panel, groups=groups
        )
    )
    grouped_auc = roc_auc_score(
        panel[TARGET].iloc[test_g],
        fit_predict(panel, panel.index[train_g], panel.index[test_g]),
    )
    print(
        f"\nSame pooled random split, but by COMPANY (no company in both halves): "
        f"ROC-AUC {grouped_auc:.3f}"
    )
    print(
        f"\n  -> The pooled score ({pooled_auc:.3f}) is LOWER than v4's, as if the leak were\n"
        "     gone. It is not: pooling mixes years in which 28% and 70% of\n"
        "     stocks rose, and no company report can tell the model which kind of\n"
        "     year it is in. Scored year by year, the numbers are higher again.\n"
        f"  -> Keeping each company on one side of the split ({grouped_auc:.3f}) does not\n"
        "     lower the score, so 'twins' (P0 STEP 4) are not the leak. Ratios repeat\n"
        "     from year to year, but returns do not - the twin gives nothing away."
    )
    return result


# ===========================================================================
# STEP 3 - C: walk-forward
# ===========================================================================
def split_c(panel: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - C: WALK-FORWARD (train on all earlier years, test on the next)")
    p_up, test_all = [], []
    for year in TEST_YEARS:
        train = panel.index[panel[YEAR] < year]
        test = panel.index[panel[YEAR] == year]
        print(
            f"  train on {YEARS[0]}-{year - 1} reports ({len(train):>5} rows)  ->  "
            f"test on {year} reports ({len(test)} rows)",
            flush=True,
        )
        p_up.append(fit_predict(panel, train, test))
        test_all.append(test)
    result = score_by_year(panel, np.concatenate(test_all), np.concatenate(p_up))
    print()
    print(
        result[["companies", "roc_auc", "rank_ic"]]
        .rename(index=label)
        .to_string(formatters=FORMATS)
    )
    print(
        f"\n  average ROC-AUC {result['roc_auc'].mean():.3f}, "
        f"average Rank IC {result['rank_ic'].mean():.3f}"
    )
    worst, best = result["roc_auc"].idxmin(), result["roc_auc"].idxmax()
    print(
        "\n  -> This is the honest test: at each step the model knows ONLY the past,\n"
        "     exactly as an investor would. Every year is a fresh exam.\n"
        f"  -> The score swings from {result.loc[worst, 'roc_auc']:.3f} ({label(worst)}) to "
        f"{result.loc[best, 'roc_auc']:.3f} ({label(best)}).\n"
        f"     v4 happened to test on {label(2018)} - the EASIEST of the four years.\n"
        "     One test year can make a signal look much better (or worse) than it is;\n"
        "     only several years tell you what to expect."
    )
    return result


# ===========================================================================
# STEP 4 - how much did the random split leak?
# ===========================================================================
def leak_size(
    random_result: pd.DataFrame, walk_result: pd.DataFrame, v4_result: pd.DataFrame
) -> None:
    banner("STEP 4 - SAME TEST YEAR, TWO METHODS: HOW MUCH DID THE RANDOM SPLIT LEAK?")
    table = pd.DataFrame(
        {
            "random split (B)": random_result.loc[TEST_YEARS, "roc_auc"],
            "walk-forward (C)": walk_result["roc_auc"],
        }
    )
    table["inflated by"] = table["random split (B)"] - table["walk-forward (C)"]
    print(
        table.rename(index=label).to_string(
            formatters={
                "random split (B)": "{:.3f}".format,
                "walk-forward (C)": "{:.3f}".format,
                "inflated by": "{:+.3f}".format,
            }
        )
    )
    print(
        "\n  -> For every year, the random split scores higher. Why? Under the random\n"
        "     split, the training set already contains 80% of the companies from the\n"
        "     test year itself - so the model has seen WHICH KIND of stock won that\n"
        "     year (in 2015 -> 2016, for example, dividend payers) before it is\n"
        "     tested on the other 20%. An investor never gets that preview.\n"
        "  -> This is LOOK-AHEAD through the training set. It does not need the\n"
        "     same company, only the same year - which is why splitting by company\n"
        "     (STEP 2) did not remove it."
    )

    PLOTS.mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(10, 5))
    x = np.arange(len(TEST_YEARS))
    ax.bar(
        x - 0.2,
        table["random split (B)"],
        width=0.4,
        color="#d1495b",
        label="random split (sees the test year)",
    )
    ax.bar(
        x + 0.2,
        table["walk-forward (C)"],
        width=0.4,
        color="#30638e",
        label="walk-forward (sees only the past)",
    )
    for xi, (r, w) in enumerate(
        zip(table["random split (B)"], table["walk-forward (C)"])
    ):
        ax.text(xi - 0.2, r + 0.005, f"{r:.2f}", ha="center", fontsize=9)
        ax.text(xi + 0.2, w + 0.005, f"{w:.2f}", ha="center", fontsize=9)
    ax.axhline(
        v4_result["roc_auc"].iloc[0],
        color="black",
        linestyle=":",
        linewidth=1,
        label=f"v4's score ({v4_result['roc_auc'].iloc[0]:.2f})",
    )
    ax.axhline(0.5, color="grey", linestyle="--", linewidth=1, label="coin flip")
    ax.set_xticks(x, [label(y) for y in TEST_YEARS])
    ax.set_ylim(0.45, 0.8)
    ax.set_ylabel("ROC-AUC on that year's companies")
    ax.set_title("Same model, same test years - only the split differs")
    ax.legend(loc="upper left", fontsize=9)
    fig.tight_layout()
    fig.savefig(PLOTS / "01_random_vs_walk_forward.png", dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {PLOTS / '01_random_vs_walk_forward.png'}")


# ===========================================================================
# STEP 5 - the model's sense of "how many stocks will rise"
# ===========================================================================
def base_rate(walk_result: pd.DataFrame) -> None:
    banner("STEP 5 - THE MODEL'S SENSE OF 'HOW MANY STOCKS WILL RISE'")
    table = walk_result[
        ["predicted_up_share", "actual_up_share", "accuracy", "majority_guess"]
    ]
    print(table.rename(index=label).to_string(float_format=lambda v: f"{v:.0%}"))
    gap = table["accuracy"] - table["majority_guess"]
    badly = gap.index[gap < -0.10]
    print(
        "\n  predicted_up_share = the model's average P(UP); majority_guess = the\n"
        "  accuracy of always answering whichever was more common that year.\n"
        "\n  -> The model's idea of how many stocks will rise comes from the years it\n"
        "     was trained on - it has no way to know a crash or a boom is coming.\n"
        f"  -> In {(gap < 0).sum()} of {len(gap)} years its accuracy is below the simplest possible\n"
        "     guess - and FAR below it in the two years the market turned:\n"
        + "".join(
            f"       {label(y)}: {table.loc[y, 'accuracy']:.0%} vs "
            f"{table.loc[y, 'majority_guess']:.0%} by always guessing the majority\n"
            for y in badly
        )
        + "     Yet its ROC-AUC was above 0.5 every year. Its RANKING still carried\n"
        "     information; its UP/DOWN CALLS did not.\n"
        "  -> This is why quant stock selection never asks 'will it rise?' but\n"
        "     'which stocks will do BETTER than the others?' - and measures the\n"
        "     answer with a ranking metric."
    )

    fig, ax = plt.subplots(figsize=(10, 5))
    x = np.arange(len(table))
    ax.bar(
        x - 0.2,
        table["actual_up_share"],
        width=0.4,
        color="#00798c",
        label="actually rose",
    )
    ax.bar(
        x + 0.2,
        table["predicted_up_share"],
        width=0.4,
        color="#edae49",
        label="model's average P(UP)",
    )
    ax.set_xticks(x, [label(y) for y in table.index])
    ax.set_ylim(0, 1)
    ax.set_ylabel("share of stocks")
    ax.set_title("Walk-forward: the model cannot see the market's mood coming")
    ax.legend()
    fig.tight_layout()
    fig.savefig(PLOTS / "02_predicted_vs_actual_up_share.png", dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {PLOTS / '02_predicted_vs_actual_up_share.png'}")


# ===========================================================================
# STEP 6 - what to measure from now on
# ===========================================================================
def lessons(walk_result: pd.DataFrame) -> None:
    banner("STEP 6 - WHAT TO MEASURE FROM NOW ON")
    ic = walk_result["rank_ic"]
    print(
        "Walk-forward Rank IC by year: "
        + ", ".join(f"{label(y)} {v:+.3f}" for y, v in ic.items())
    )
    print(
        f"mean {ic.mean():+.3f}, std {ic.std():.3f}, mean/std (ICIR) {ic.mean() / ic.std():.2f}"
    )
    print(
        "\n  1. Always split by TIME. Train on the past, test on later years, and\n"
        "     report EVERY test year - not one number.\n"
        "  2. Judge a stock-selection signal by how well it RANKS stocks within a\n"
        "     year (ROC-AUC per year, or better, Rank IC), not by accuracy.\n"
        "  3. Look at the spread across years as well as the average: ICIR (mean\n"
        "     IC / its std) says how dependable a signal is.\n"
        "\n  Next - P2: forget the model for a moment and test each ratio on its own\n"
        "  as a 'factor': its Rank IC in every year, and how the stocks it ranks\n"
        "  highest actually performed."
    )


def main() -> None:
    panel = load_panel()
    print(
        f"Panel: {len(panel)} rows (company x year), {panel[YEAR].nunique()} report years"
    )
    v4_result = split_a(panel)
    random_result = split_b(panel)
    walk_result = split_c(panel)
    leak_size(random_result, walk_result, v4_result)
    base_rate(walk_result)
    lessons(walk_result)


if __name__ == "__main__":
    main()
