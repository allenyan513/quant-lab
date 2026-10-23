"""
validate.py  (P6.4 - can the new monthly panel be trusted?)
===========================================================
No API calls. Reads the panel (6.3c), the statements (6.3b), the Kaggle
files (Phase 1) and, read-only, the Neon dev DB's SEC filing dates.

    python validate.py

    STEP 1  Coverage over time: companies, exits, entries - where to start?
    STEP 2  Filing dates: FMP vs the SEC's own record (EDGAR, via Neon)
    STEP 3  Against Kaggle: the same companies' 2018 numbers and 2019 returns
    STEP 4  A first look at the factors: does Phase 1 hold out of sample?
"""

from __future__ import annotations

import warnings

import fmp
import numpy as np
import pandas as pd
import psycopg2
import universe

OUT = universe.OUT
KAGGLE = fmp.ROOT / "data" / "raw"
MIN_GROUP = 30      # a (month, sector) group needs this many stocks to be ranked (as P3)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ===========================================================================
# STEP 1 - COVERAGE OVER TIME
# ===========================================================================
def coverage(p: pd.DataFrame) -> None:
    banner("STEP 1 - COVERAGE OVER TIME: COMPANIES, EXITS, ENTRIES")
    first = p.groupby("cik")["month"].min()
    rows = {}
    for year in range(2019, 2026):
        dec = pd.Period(f"{year}-12", "M")
        alive = p.loc[p["month"] == dec, "cik"].unique()
        window = p[(p["month"] > dec) & (p["month"] <= dec + 12) & p["cik"].isin(alive)]
        exits = window.loc[window["delist"] != "", "cik"].nunique()
        entries = ((first > dec) & (first <= dec + 12)).sum()
        rows[f"Dec {year}"] = {"companies": len(alive), "exit next 12m": exits,
                               "exit rate": exits / len(alive), "entries next 12m": entries}
    t = pd.DataFrame(rows).T
    print("Company level (one row per CIK), all companies, not only eligible:\n")
    print(t.to_string(formatters={"companies": "{:,.0f}".format, "exit next 12m": "{:,.0f}".format,
                                  "exit rate": "{:.1%}".format, "entries next 12m": "{:,.0f}".format}))
    e = p[p["eligible"]].groupby("month").size()
    print("\nEligible companies per month, by year (min / median / max):")
    for year, g in e.groupby(e.index.year):
        print(f"  {year}: {g.min():,} / {g.median():,.0f} / {g.max():,}")


# ===========================================================================
# STEP 2 - FILING DATES VS THE SEC
# ===========================================================================
def filing_dates() -> None:
    banner("STEP 2 - FILING DATES: FMP VS THE SEC'S OWN RECORD (EDGAR, VIA NEON)")
    with psycopg2.connect(fmp.read_env("NEON_URL")) as conn, conn.cursor() as cur:
        cur.execute("select cik, form, report_date, filed_date from data_sec_filings "
                    "where form in ('10-K', '10-Q')")
        sec = pd.DataFrame(cur.fetchall(), columns=["cik", "form", "report_date", "filed_date"])
    sec["report_date"] = pd.to_datetime(sec["report_date"])
    sec["filed_date"] = pd.to_datetime(sec["filed_date"])
    sec = sec.sort_values("filed_date").drop_duplicates(["cik", "report_date"])  # first filing
    s = pd.read_parquet(OUT / "statements.parquet", columns=["cik", "kind", "date", "known_at",
                                                              "known_imputed"])
    s["kind_form"] = s["kind"].map({"quarter": "10-Q", "annual": "10-K"})
    # A Q4 "quarter" row is filed with the 10-K; match every row on its
    # period end, whatever the form.
    m = s.merge(sec, left_on=["cik", "date"], right_on=["cik", "report_date"])
    m["gap"] = (m["known_at"].dt.normalize() - m["filed_date"]).dt.days
    print(f"SEC filings in Neon: {len(sec):,} 10-K/10-Q for {sec['cik'].nunique():,} companies "
          f"({sec['filed_date'].min():%Y-%m} to {sec['filed_date'].max():%Y-%m})")
    print(f"Matched to FMP periods: {len(m):,}\n")
    for imputed, g in m.groupby("known_imputed"):
        label = "FMP date was a placeholder -> deadline used" if imputed else "FMP's own date"
        print(f"  {label}: {len(g):,} periods")
        print(f"    same day as the SEC: {(g['gap'] == 0).mean():.1%}   "
              f"FMP EARLIER than the SEC (look-ahead!): {(g['gap'] < 0).mean():.1%}   "
              f"FMP later: {(g['gap'] > 0).mean():.1%}  (median gap {g['gap'].median():+.0f} days)")
    # Is "FMP earlier" real look-ahead? The SEC dates a filing accepted after
    # 5:30 pm New York time as filed the NEXT business day - but it is public
    # that evening, and FMP records the acceptance time itself.
    own = m[~m["known_imputed"]]
    early = own[own["gap"] < 0]
    after_hours = (early["known_at"].dt.hour * 60 + early["known_at"].dt.minute) >= 17 * 60 + 30
    one_day = early["gap"] == -1
    print(f"\n  Of FMP's own dates that are earlier: {one_day.mean():.0%} by exactly one day, and "
          f"{after_hours.mean():.0%} accepted after 5:30 pm -")
    print(f"  the SEC's next-day rule, not look-ahead. Earlier by MORE than a day: "
          f"{(early['gap'] < -1).sum():,} periods ({(early['gap'] < -1).sum() / len(own):.1%})")


# ===========================================================================
# STEP 3 - AGAINST KAGGLE
# ===========================================================================
def against_kaggle() -> None:
    banner("STEP 3 - AGAINST KAGGLE: THE SAME COMPANIES' 2018 NUMBERS AND 2019 RETURNS")
    k = pd.read_csv(KAGGLE / "2018_Financial_Data.csv",
                    usecols=["Unnamed: 0", "Revenue", "Net Income", "2019 PRICE VAR [%]"])
    k.columns = ["symbol", "revenue_k", "net_income_k", "return_2019_k"]
    s = pd.read_parquet(OUT / "statements.parquet", columns=["symbol", "kind", "date", "revenue",
                                                              "netIncome"])
    a = s[(s["kind"] == "annual") & (s["date"].dt.year == 2018)].drop_duplicates("symbol")
    m = k.merge(a, on="symbol")
    print(f"Kaggle 2018 companies: {len(k):,}; also in our annual statements: {len(m):,}\n")
    for ours, theirs in (("revenue", "revenue_k"), ("netIncome", "net_income_k")):
        d = m[[ours, theirs]].dropna()
        rel = (d[ours] - d[theirs]).abs() / d[theirs].abs().clip(lower=1)
        print(f"  {ours:<10} within 1%: {(rel < 0.01).mean():.1%}   within 10%: {(rel < 0.10).mean():.1%}"
              f"   (n = {len(d):,})")

    step1 = pd.read_parquet(OUT / "monthly_step1.parquet", columns=["symbol", "month", "adj_close"])
    dec18 = step1[step1["month"] == pd.Period("2018-12", "M")].set_index("symbol")["adj_close"]
    dec19 = step1[step1["month"] == pd.Period("2019-12", "M")].set_index("symbol")["adj_close"]
    ours = (dec19 / dec18 - 1).rename("return_2019") * 100
    r = k.merge(ours, left_on="symbol", right_index=True).dropna()
    r = r[r["return_2019_k"].abs() < 1000]                  # Kaggle's own data errors (P5)
    diff = r["return_2019"] - r["return_2019_k"]
    print(f"\n  2019 return, ours (with dividends) vs Kaggle (price only), n = {len(r):,}:")
    print(f"    rank correlation {r['return_2019'].corr(r['return_2019_k'], method='spearman'):.3f};"
          f" median difference {diff.median():+.1f} points; within 5 points: "
          f"{(diff.abs() < 5).mean():.1%}")


# ===========================================================================
# STEP 4 - A FIRST LOOK AT THE FACTORS
# ===========================================================================
# P2's direction for each factor (+1 = higher is better, -1 = lower).
DIRECTION = {"profitable": +1, "earnings_yield": +1, "return_on_capital": +1, "fcf_margin": +1,
             "altman_z": +1, "share_issuance": -1, "dividend_yield": +1, "roa": +1,
             "gross_profitability": +1, "book_to_market": +1, "asset_growth": -1,
             "size": -1, "momentum_12_1": +1, "reversal_1m": -1}
# Phase 1 (P3), the within-sector Rank IC on YEARLY data, for comparison.
PHASE1 = {"profitable": 0.131, "earnings_yield": 0.138, "return_on_capital": 0.153,
          "fcf_margin": 0.126, "altman_z": 0.121, "share_issuance": 0.105, "dividend_yield": 0.081,
          "roa": 0.145, "gross_profitability": 0.071, "book_to_market": -0.043,
          "asset_growth": -0.033, "size": -0.139, "momentum_12_1": 0.035}


def sector_rank(values: pd.DataFrame, keys: list[pd.Series]) -> pd.DataFrame:
    """Percentile rank within (month, sector). A group too small, or where
    every value is the same, has no ranking: its tied rank, 0.5 + 1/(2n),
    would depend on the group's size and fake a signal (the P3 lesson;
    P7.4 met it again with 'profitable' among profitable companies)."""
    g = values.groupby(keys)
    usable = (g.transform("count") >= MIN_GROUP) & (g.transform("nunique") > 1)
    return g.rank(pct=True).where(usable)


def monthly_ic(p: pd.DataFrame) -> pd.DataFrame:
    names = list(DIRECTION)
    scores = p[names] * pd.Series(DIRECTION)
    keys = [p["month"], p["sector"]]
    x = sector_rank(scores, keys)
    y = sector_rank(p[["ret_next"]], keys)["ret_next"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.DataFrame({m: x.loc[idx].corrwith(y.loc[idx], method="spearman")
                             for m, idx in p.groupby("month").groups.items()}).T


def factor_look(p: pd.DataFrame) -> None:
    banner("STEP 4 - A FIRST LOOK AT THE FACTORS: DOES PHASE 1 HOLD OUT OF SAMPLE?")
    e = p[p["eligible"]]
    rows = {}
    for label, sample in (("all eligible", e), ("without micro-caps", e[e["mcap"] >= 300e6])):
        ic = monthly_ic(sample)
        n = ic.notna().sum()
        rows[label] = pd.DataFrame({"mean IC": ic.mean(), "t-stat": ic.mean() / ic.std() * np.sqrt(n),
                                    "months > 0": (ic > 0).mean()})
    t = pd.concat(rows, axis=1)
    t[("Phase 1", "yearly IC")] = pd.Series(PHASE1)
    t = t.sort_values(("all eligible", "t-stat"), ascending=False)
    print("Within-sector Rank IC with NEXT MONTH's return, 2021-01 to 2026-08, theory's\n"
          "direction (P2). Phase 1 column: P3's within-sector IC on yearly data.\n")
    print(t.to_string(float_format=lambda v: f"{v:+.3f}"))
    print("\n  A monthly IC is naturally smaller than a yearly one: one month's return\n"
          "  is mostly noise. With 68 months, |t| above ~2 is unlikely to be luck.")


NOTES = (
    "  -> COVERAGE: company exits run 6-10% a year from 2023 on, but only 1.8%\n"
    "     (2021) and 3.3% (2022): FMP still misses some companies that died in\n"
    "     2021-2022. So 2021-2022 carry a little survivorship bias; 2023 on is\n"
    "     clean. Every result should also be shown for 2023 onward.\n"
    "  -> FILING DATES are right: 89% match the SEC to the day; most of the\n"
    "     rest are the SEC's after-hours rule (FMP keeps the true, earlier\n"
    "     time). Only ~0.4% differ by more than a day.\n"
    "  -> KAGGLE AGREES where it should: 2018 net income within 1% for 94%,\n"
    "     2019 returns rank-correlated 0.976, ours ~1 point higher (dividends).\n"
    "  -> FACTORS, out of sample: Phase 1's main finding HOLDS. Profit measures\n"
    "     (ROA, return on capital, earnings yield, FCF margin, profitable) have\n"
    "     monthly ICs of +0.08 to +0.09, positive in 76%+ of 68 months - and\n"
    "     still +0.05 without micro-caps. Share issuance and dividend yield too.\n"
    "  -> What CHANGED: Altman Z is weak here and turns negative without\n"
    "     micro-caps (Phase 1: one of the most robust). Momentum works on\n"
    "     monthly data (+0.047) - Phase 1's yearly files could not measure it.\n"
    "     Bigger still beats smaller (size reversed, as in Phase 1).\n"
    "  -> Caution: fundamentals change slowly, so neighbouring months' ICs are\n"
    "     correlated and these t-stats are too high. P8 corrects for that\n"
    "     (Newey-West)."
)


def main() -> None:
    p = pd.read_parquet(OUT / "monthly_panel.parquet")
    coverage(p)
    filing_dates()
    against_kaggle()
    factor_look(p)
    print(f"\nWhat to notice:\n{NOTES}")


if __name__ == "__main__":
    main()
