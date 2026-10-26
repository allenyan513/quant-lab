"""
check_grades.py  (P11.1b - can the analysts' rating changes be trusted?)
=========================================================================
No API calls: reads the answers download_grades.py cached, P6's panel and
P10's earnings announcements.

    python check_grades.py

    STEP 1  One scale: map every broker's words to 1 (strong sell) .. 5 (strong buy)
    STEP 2  What kind of events? Maintain / upgrade / downgrade, by year
    STEP 3  Coverage: which study companies get rating changes?
    STEP 4  How many follow an earnings announcement? (the overlap with P10)
    STEP 5  The monthly counts: how many analysts, and WHEN is each row known?

Saves data/p11/rating_changes.parquet: one row per (symbol, date, broker)
and data/p11/rating_counts.parquet: one row per (symbol, month).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CACHE = ROOT / "data" / "fmp_cache" / "grades"
COUNTS = ROOT / "data" / "fmp_cache" / "grades-historical"
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
ANNOUNCEMENTS = ROOT / "data" / "p10" / "announcement_signals.parquet"
OUT = ROOT / "data" / "p11"

# Brokers use their own words; on a common 5-point scale (as the monthly
# consensus counts in grades-historical): 5 strong buy .. 1 strong sell.
SCALE = {
    5: ["strong buy", "top pick", "conviction buy", "buy (conviction)"],
    4: ["buy", "outperform", "overweight", "positive", "accumulate", "add", "market outperform",
        "sector outperform", "outperformer", "long-term buy", "long term buy", "moderate buy",
        "speculative buy", "above average", "trading buy", "overweight (high risk)",
        "action list buy", "gradually accumulate"],
    3: ["hold", "neutral", "market perform", "equal weight", "equal-weight", "sector weight",
        "sector perform", "peer perform", "perform", "in-line", "inline", "in line", "mixed",
        "market weight", "sector neutral", "average", "fair value", "neutral (high risk)",
        "mkt perform", "speculative hold"],
    2: ["underweight", "underperform", "reduce", "sector underperform", "market underperform",
        "moderate sell", "negative", "underperformer", "below average", "sector underweight"],
    1: ["sell", "strong sell"],
}
WORDS = {w: s for s, ws in SCALE.items() for w in ws}

# What to notice, written AFTER running.
SCALE_NOTES = """\
  * 42 distinct words from ~500 brokers, and all but 8 records map onto
    the 5-point scale (the rest - "cautious", "not rated", "tender" - stay
    missing).
  * The 100% agreement with FMP's own label only shows our mapping is
    consistent: FMP derives 'upgrade' / 'downgrade' from the same two
    words. It cannot catch a wrong date - STEP 4 and 11.2's event study do."""
EVENT_NOTES = """\
  * 'maintain' (a broker repeats its rating, usually with a new price target)
    is 66-90% of the records, and it grows 13k -> 49k a year from 2019 to 2025.
    That growth is FMP collecting more, not analysts changing behaviour - a
    signal that counts records would drift with it.
  * Actual up/downgrades are steady at ~5,000-7,000 a year: the events to use.
  * 2022 (the bear market) has almost two downgrades per upgrade. A
    market-wide tilt like that is why signals are ranked within each month."""
COVER_NOTES = """\
  * Coverage follows size: half the large companies have an up/downgrade in
    any 90 days, only 5% of the micro-caps do.
  * So for ~78% of company-months the change signal is simply 'nothing
    happened' - the ties problem again (P8): those months must count as
    neutral (0), not be ranked, and fifths need care.
  * Unlike P8's factors, which were strongest in micro-caps, this signal
    lives where the money is - the same as SUE in P10."""
EARNINGS_NOTES = """\
  * 14% of up/downgrades come on the day of or the day after earnings, 27%
    within 10 days: analysts react to the same news as SUE. 11.4 must show
    the rating signal adds something beyond SUE.
  * But 57% come more than a month after the latest announcement - these
    are not earnings-driven and are where any new information would be."""
COUNT_NOTES = """\
  * A second source: about 5 analysts per company-month, mostly buys. It
    counts more analysts than the change records (AAPL: 45 vs ~29 brokers
    with a recent record), so the two agree only loosely (corr ~0.06).
  * NOT a real monthly series before 2025. In 2021-2024 most months are
    frozen (under 5% of companies change - a stale copy of the month
    before), then a burst refreshes 50-95% at once (2021-03, mid-2022,
    mid-2024). Only from 2025 do ~40% of rows move every month.
  * So a row dated m is FMP's last refresh, not what analysts thought in
    month m; the timing test below averages over that mess. The change in
    the consensus is 0 for most stocks in frozen months and then jumps -
    the 11.3 report card showed it: groups of 2-6 stocks in frozen months
    made the $10B+ 'consensus fell' group look like -1.5% a month.
  * Decision: the monthly counts are NOT used as signals in P11. The
    rating-change records (dated events, checked by 11.2's event study)
    are."""


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def load() -> pd.DataFrame:
    rows = []
    for path in CACHE.glob("*.json"):
        rows.extend(json.loads(path.read_text())["data"] or [])
    g = pd.DataFrame(rows)
    g["date"] = pd.to_datetime(g["date"])
    for c in ("previousGrade", "newGrade", "action", "gradingCompany"):
        g[c] = g[c].fillna("").astype(str).str.strip()
    return g.drop_duplicates(["symbol", "date", "gradingCompany", "newGrade"]).reset_index(drop=True)


# ===========================================================================
# STEP 1 - ONE SCALE
# ===========================================================================
def scale(g: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 1 - ONE SCALE: EVERY BROKER'S WORDS -> 1 (STRONG SELL) .. 5 (STRONG BUY)")
    for c in ("previousGrade", "newGrade"):
        g[c.replace("Grade", "_score")] = g[c].str.lower().map(WORDS)
    words = g["newGrade"].str.lower().value_counts()
    mapped = words[words.index.isin(WORDS)].sum() / words.sum()
    print(f"Rating records: {len(g):,} for {g['symbol'].nunique():,} symbols, "
          f"{g['date'].min():%Y-%m} .. {g['date'].max():%Y-%m}; distinct words: {len(words):,}")
    print(f"Records whose new rating maps onto the scale: {mapped:.1%}\n")
    print("The 12 most common unmapped words (left as missing):\n")
    un = words[~words.index.isin(WORDS) & (words.index != "")].head(12)
    print(un.to_string() if len(un) else "  (none)")
    # Cross-check with FMP's own label: an upgrade should go UP the scale.
    ch = g[g["action"].isin(["upgrade", "downgrade"]) & g["new_score"].notna() & g["previous_score"].notna()]
    step = np.sign(ch["new_score"] - ch["previous_score"])
    agree = ((ch["action"] == "upgrade") & (step > 0)) | ((ch["action"] == "downgrade") & (step < 0))
    same = step == 0
    print(f"\nFMP's 'upgrade' / 'downgrade' vs the direction on our scale ({len(ch):,} records):")
    print(f"  same direction {agree.mean():.1%}; scale says no change {same.mean():.1%}; "
          f"opposite {(~agree & ~same).mean():.1%}")
    if SCALE_NOTES:
        print(f"\nWhat to notice:\n{SCALE_NOTES}")
    return g


# ===========================================================================
# STEP 2 - WHAT KIND OF EVENTS?
# ===========================================================================
def events(g: pd.DataFrame) -> None:
    banner("STEP 2 - WHAT KIND OF EVENTS? MAINTAIN / UPGRADE / DOWNGRADE, BY YEAR")
    r = g[g["date"] >= "2019-01-01"]
    t = r.groupby(r["date"].dt.year)["action"].value_counts().unstack(fill_value=0)
    keep = [c for c in ("upgrade", "downgrade", "maintain", "init", "reiterated") if c in t.columns]
    other = t.drop(columns=keep).sum(axis=1)
    t = t[keep].assign(other=other).astype(int)
    t["total"] = t.sum(axis=1)
    print("Records by year and FMP's action label:\n")
    print(t.to_string(formatters={c: "{:,}".format for c in t.columns}))
    if EVENT_NOTES:
        print(f"\nWhat to notice:\n{EVENT_NOTES}")


# ===========================================================================
# STEP 3 - COVERAGE
# ===========================================================================
def coverage(g: pd.DataFrame) -> None:
    banner("STEP 3 - COVERAGE: WHICH STUDY COMPANIES GET RATING CHANGES?")
    p = pd.read_parquet(PANEL, columns=["ticker", "month", "eligible", "size_group"])
    e = p[p["eligible"]].copy()
    e["month_end"] = e["month"].dt.to_timestamp(how="end").dt.normalize()
    moves = g[g["action"].isin(["upgrade", "downgrade"])][["symbol", "date"]].rename(columns={"symbol": "ticker"})
    anyrec = g[["symbol", "date"]].rename(columns={"symbol": "ticker"})
    out = {}
    for label, ev in (("any record", anyrec), ("an up/downgrade", moves)):
        m = pd.merge_asof(e.sort_values("month_end"), ev.sort_values("date"), left_on="month_end",
                          right_on="date", by="ticker", direction="backward", allow_exact_matches=False)
        m["hit"] = (m["month_end"] - m["date"]).dt.days <= 90
        out[f"{label} in 90 days"] = m.groupby("size_group", observed=True)["hit"].mean()
        out[f"{label} in 90 days"]["all eligible"] = m["hit"].mean()
    t = pd.DataFrame(out)
    print("Eligible company-months (2021-01 .. 2026-08) with a rating record / an actual\n"
          "upgrade or downgrade in the 90 days before the month's end:\n")
    print(t.to_string(float_format=lambda v: f"{v:.0%}"))
    if COVER_NOTES:
        print(f"\nWhat to notice:\n{COVER_NOTES}")


# ===========================================================================
# STEP 4 - HOW MANY FOLLOW AN EARNINGS ANNOUNCEMENT?
# ===========================================================================
def near_earnings(g: pd.DataFrame) -> None:
    banner("STEP 4 - HOW MANY FOLLOW AN EARNINGS ANNOUNCEMENT? (THE OVERLAP WITH P10)")
    a = pd.read_parquet(ANNOUNCEMENTS, columns=["symbol", "date"]).rename(columns={"date": "ann"}).sort_values("ann")
    mv = g[g["action"].isin(["upgrade", "downgrade"]) & (g["date"] >= "2020-07-01")].sort_values("date")
    m = pd.merge_asof(mv, a, left_on="date", right_on="ann", by="symbol", direction="backward")
    days = (m["date"] - m["ann"]).dt.days
    bins = [-1, 0, 1, 3, 10, 30, 60, 10_000]
    labels = ["same day", "1 day after", "2-3 days", "4-10 days", "11-30 days", "31-60 days", "61+ days"]
    t = pd.cut(days, bins=bins, labels=labels).value_counts(normalize=True).reindex(labels)
    print(f"Up/downgrades since 2020-07: {len(mv):,}. Days since that company's latest\n"
          "earnings announcement (P10):\n")
    print(t.to_string(float_format=lambda v: f"{v:.1%}"))
    print(f"\n  no announcement before it (in the data): {days.isna().mean():.1%}")
    if EARNINGS_NOTES:
        print(f"\nWhat to notice:\n{EARNINGS_NOTES}")


# ===========================================================================
# STEP 5 - THE MONTHLY COUNTS
# ===========================================================================
LEVELS = ["analystRatingsStrongBuy", "analystRatingsBuy", "analystRatingsHold",
          "analystRatingsSell", "analystRatingsStrongSell"]


def counts(g: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 5 - THE MONTHLY COUNTS: HOW MANY ANALYSTS, AND WHEN IS EACH ROW KNOWN?")
    rows = []
    for path in COUNTS.glob("*.json"):
        rows.extend(json.loads(path.read_text())["data"] or [])
    h = pd.DataFrame(rows)
    h["month"] = pd.to_datetime(h["date"]).dt.to_period("M")
    h["analysts"] = h[LEVELS].sum(axis=1)
    h["mean_score"] = (h[LEVELS] * [5, 4, 3, 2, 1]).sum(axis=1) / h["analysts"].where(h["analysts"] > 0)
    h = h.drop(columns="date").drop_duplicates(["symbol", "month"]).sort_values(["symbol", "month"])
    print(f"Rows: {len(h):,} for {h['symbol'].nunique():,} symbols, {h['month'].min()} .. {h['month'].max()} "
          f"(every row is dated the 1st of its month)")
    r = h[h["month"] >= pd.Period("2021-01", "M")]
    print(f"Analysts per row since 2021: median {r['analysts'].median():.0f}, "
          f"mean score {r['mean_score'].mean():.2f} (3 = hold, 4 = buy)\n")

    # Is it really monthly? The share of rows whose counts differ from the
    # same company's row a month before.
    prev = h.groupby("symbol")[LEVELS].shift(1)
    moved = (h[LEVELS] != prev).any(axis=1).where(prev.notna().all(axis=1))
    by = moved.groupby(h["month"]).mean()
    by = by[by.index >= pd.Period("2020-01", "M")]
    t = pd.DataFrame({"months": by.groupby(by.index.year).size(),
                      "under 5% moved": (by < 0.05).groupby(by.index.year).sum(),
                      "median share moved": by.groupby(by.index.year).median()})
    print("Rows whose counts changed from the month before - each year, how many\n"
          "months are nearly frozen (under 5% of companies moved):\n")
    print(t.to_string(formatters={"median share moved": "{:.0%}".format}))
    print()

    # Timing: does the change from row m-1 to row m follow the up/downgrades
    # made before month m starts (the row is a snapshot on the 1st), during
    # month m, or after it?
    h["change"] = h.groupby("symbol")["mean_score"].diff()
    mv = g[g["action"].isin(["upgrade", "downgrade"])]
    net = (mv["action"] == "upgrade").astype(int) * 2 - 1
    net = net.groupby([mv["symbol"], mv["date"].dt.to_period("M").rename("month")]).sum()
    x = h[(h["month"] >= pd.Period("2021-01", "M")) & h["change"].notna()].set_index(["symbol", "month"])
    print("Correlation of the change in mean score (row m minus row m-1) with the net\n"
          "upgrades (upgrades minus downgrades) in the rating-change records of:\n")
    for k, label in ((2, "month m-2"), (1, "month m-1 (before the row's date)"),
                     (0, "month m   (after the row's date)"), (-1, "month m+1")):
        moved = net.copy()
        moved.index = moved.index.set_levels(moved.index.levels[1] + k, level=1)
        v = x.join(moved.rename("net"), how="left")["net"].fillna(0)
        print(f"  {label:<34} {x['change'].corr(v):6.3f}")
    if COUNT_NOTES:
        print(f"\nWhat to notice:\n{COUNT_NOTES}")
    return h


def main() -> None:
    g = load()
    g = scale(g)
    events(g)
    coverage(g)
    near_earnings(g)
    h = counts(g)
    OUT.mkdir(parents=True, exist_ok=True)
    g.to_parquet(OUT / "rating_changes.parquet")
    h.to_parquet(OUT / "rating_counts.parquet")


if __name__ == "__main__":
    main()
