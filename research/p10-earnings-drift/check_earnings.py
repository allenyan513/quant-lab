"""
check_earnings.py  (P10.1b - can the earnings announcements be trusted?)
=========================================================================
No API calls: reads the answers download_earnings.py cached, P6's panel and
P6's statements (with the SEC acceptance times).

    python check_earnings.py

    STEP 1  Coverage: which study companies have announcements and estimates?
    STEP 2  Dates: announcement vs the SEC filing of the same quarter
    STEP 3  Numbers: analysts' EPS vs EPS from the statements
    STEP 4  Surprises: how often do companies beat the estimate?
    STEP 5  Where the estimates go wrong: EPS vs revenue, by year and sector

Saves data/p10/announcements.parquet: one row per (symbol, announcement).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CACHE = ROOT / "data" / "fmp_cache" / "earnings"
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
STATEMENTS = ROOT / "data" / "p6" / "statements.parquet"
OUT = ROOT / "data" / "p10"
STUDY_FROM = pd.Period("2021-01", "M")
MATCH_DAYS = 120       # an announcement belongs to the latest quarter that ended up to 120 days before it
# A revenue surprise beyond +-50% is almost never real for a $2B+ company:
# actual and estimate measure different things (STEP 5). 10.2 drops them.
MAX_REVENUE_SURPRISE = 0.5

# What to notice, written AFTER running.
COVER_NOTES = (
    "  -> 96% of eligible company-months had an announcement in the 4 months\n"
    "     before, and 84% an analysts' estimate for it - 99% of companies over\n"
    "     $10B, 64% of micro-caps (fewer analysts follow tiny firms).\n"
    "  -> Good news for the question that matters (9.7): the big companies,\n"
    "     where our 18 factors failed, are almost fully covered."
)
DATE_NOTES = (
    "  -> The announcement comes first: 54% are filed with the SEC the same\n"
    "     day, 12% the next day (released after the close, 10-Q filed the\n"
    "     next morning - Apple, below), 31% 2-60 days later (a press release,\n"
    "     the 10-Q weeks after). So these dates bring the news EARLIER than\n"
    "     P6's statements did.\n"
    "  -> 3% are filed BEFORE FMP's announcement date: there FMP's date is\n"
    "     probably late. A late date only makes the signal late, not a leak.\n"
    "     (An EARLY wrong date would leak - this check cannot see those.)"
)
NUMBER_NOTES = (
    "  -> Analysts' 'actual' EPS tracks GAAP EPS (rank correlation 0.88, same\n"
    "     sign 92%) but is a different number: only half are within 5%, and\n"
    "     it is higher 56% of the time - it leaves out one-off items. It is\n"
    "     the number the estimate forecasts, so a surprise must compare\n"
    "     FMP's actual with FMP's estimate - never GAAP EPS with an estimate.\n"
    "  -> Apple: announced after the close, SEC filing at 6 am the next day;\n"
    "     both EPS figures agree to the cent."
)
SURPRISE_NOTES = (
    "  -> 57-64% of companies 'beat' every year; only 32-38% miss. Companies\n"
    "     steer analysts toward beatable numbers (Matsumoto 2002): a beat is\n"
    "     the NORM. So the signal must be relative - how big a surprise,\n"
    "     ranked against other companies that month - not beat yes/no."
)
ERROR_NOTES = (
    "  -> EPS surprises behave: 1% exceed 5% of the share price, every year.\n"
    "  -> Revenue estimates often measure something else: AECOM's estimate is\n"
    "     half the actual for years (net service revenue vs total revenue);\n"
    "     banks, energy, utilities and REITs - where 'revenue' has several\n"
    "     definitions - are worst; 2020 worst of all (36%).\n"
    "  -> Decision for 10.2: revenue surprises beyond +-50% are set to\n"
    "     missing (MAX_REVENUE_SURPRISE); ranks limit the damage of the rest.\n"
    "     EPS surprise is the main signal, revenue surprise a second one."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def load() -> pd.DataFrame:
    rows = []
    for path in CACHE.glob("*.json"):
        for r in json.loads(path.read_text())["data"] or []:
            rows.append(r)
    a = pd.DataFrame(rows)
    a["date"] = pd.to_datetime(a["date"])
    for c in ("epsActual", "epsEstimated", "revenueActual", "revenueEstimated"):
        a[c] = pd.to_numeric(a[c], errors="coerce")
    a = a[a["epsActual"].notna() | a["revenueActual"].notna()]          # drop future dates
    return a.drop_duplicates(["symbol", "date"]).sort_values(["symbol", "date"]).reset_index(drop=True)


# ===========================================================================
# STEP 1 - COVERAGE
# ===========================================================================
def coverage(a: pd.DataFrame, p: pd.DataFrame) -> None:
    banner("STEP 1 - COVERAGE: WHICH STUDY COMPANIES HAVE ANNOUNCEMENTS AND ESTIMATES?")
    print(f"Announcements with a reported number: {len(a):,} for {a['symbol'].nunique():,} symbols, "
          f"{a['date'].min():%Y-%m} .. {a['date'].max():%Y-%m}")
    recent = a[a["date"] >= "2020-07-01"]
    print(f"Since 2020-07: {len(recent):,}; with an EPS estimate: {recent['epsEstimated'].notna().mean():.0%}, "
          f"with a revenue estimate: {recent['revenueEstimated'].notna().mean():.0%}\n")
    # A company-month is covered if its ticker announced within the 4 months before.
    e = p[p["eligible"]][["ticker", "month", "size_group"]].copy()
    e["month_end"] = e["month"].dt.to_timestamp(how="end").dt.normalize()
    last = a[["symbol", "date", "epsEstimated"]].rename(columns={"symbol": "ticker"}).sort_values("date")
    m = pd.merge_asof(e.sort_values("month_end"), last, left_on="month_end", right_on="date",
                      by="ticker", direction="backward", allow_exact_matches=False)
    m["recent"] = (m["month_end"] - m["date"]).dt.days <= 123
    m["with estimate"] = m["recent"] & m["epsEstimated"].notna()
    t = m.groupby("size_group", observed=True)[["recent", "with estimate"]].mean()
    t.loc["all eligible"] = m[["recent", "with estimate"]].mean()
    print("Eligible company-months (2021-01 .. 2026-08) with an announcement in the 4 months\n"
          "before the month's end, and with an analysts' EPS estimate for it:\n")
    print(t.to_string(float_format=lambda v: f"{v:.0%}"))
    if COVER_NOTES:
        print(f"\nWhat to notice:\n{COVER_NOTES}")


# ===========================================================================
# STEP 2 - DATES
# ===========================================================================
def match_quarters(a: pd.DataFrame, s: pd.DataFrame) -> pd.DataFrame:
    """Each announcement -> the latest quarter that ended before it (within
    MATCH_DAYS), with that quarter's SEC acceptance time and statements."""
    q = s[s["kind"] == "quarter"][["symbol", "date", "known_at", "known_imputed", "netIncome",
                                   "weightedAverageShsOut"]].rename(columns={"date": "period_end"})
    q = q.dropna(subset=["period_end"]).sort_values("period_end")
    m = pd.merge_asof(a.sort_values("date"), q, left_on="date", right_on="period_end", by="symbol",
                      direction="backward", tolerance=pd.Timedelta(days=MATCH_DAYS))
    return m


def dates(m: pd.DataFrame) -> None:
    banner("STEP 2 - DATES: ANNOUNCEMENT VS THE SEC FILING OF THE SAME QUARTER")
    r = m[(m["date"] >= "2020-07-01") & m["known_at"].notna() & ~m["known_imputed"].fillna(True).astype(bool)]
    gap = (r["known_at"].dt.normalize() - r["date"]).dt.days
    since_end = (r["date"] - r["period_end"]).dt.days
    bins = [-10_000, -2, -1, 0, 1, 7, 30, 60, 10_000]
    labels = ["filed 2+ days BEFORE", "filed 1 day before", "same day", "filed 1 day after",
              "2-7 days after", "8-30 days after", "31-60 days after", "61+ days after"]
    t = pd.cut(gap, bins=bins, labels=labels).value_counts(normalize=True).reindex(labels)
    print(f"Announcements since 2020-07 matched to a quarter with a real SEC acceptance time:\n"
          f"{len(r):,} of {len(m[m['date'] >= '2020-07-01']):,}.\n")
    print("SEC filing date minus announcement date:\n")
    print(t.to_string(float_format=lambda v: f"{v:.1%}"))
    print(f"\n  Median: announcement {since_end.median():.0f} days after the quarter ends; "
          f"filing {gap.median():.0f} days after the announcement.")
    if DATE_NOTES:
        print(f"\nWhat to notice:\n{DATE_NOTES}")


# ===========================================================================
# STEP 3 - NUMBERS
# ===========================================================================
def numbers(m: pd.DataFrame) -> None:
    banner("STEP 3 - NUMBERS: ANALYSTS' EPS VS EPS FROM THE STATEMENTS")
    r = m[(m["date"] >= "2020-07-01") & m["epsActual"].notna() & (m["weightedAverageShsOut"] > 0)].copy()
    r["eps_gaap"] = r["netIncome"] / r["weightedAverageShsOut"]
    r = r[r["eps_gaap"].notna()]
    close = np.isclose(r["epsActual"], r["eps_gaap"], rtol=0.05, atol=0.01)
    same_sign = np.sign(r["epsActual"]) == np.sign(r["eps_gaap"])
    print(f"{len(r):,} announcements since 2020-07 with a matching quarter's net income and shares.\n")
    print(f"  rank correlation, analysts' EPS vs net income / shares: "
          f"{r['epsActual'].corr(r['eps_gaap'], method='spearman'):.3f}")
    print(f"  within 5% (or 1 cent): {close.mean():.0%}")
    print(f"  same sign (both profit or both loss): {same_sign.mean():.0%}")
    big = r["epsActual"] > r["eps_gaap"]
    print(f"  analysts' EPS higher than GAAP EPS: {big.mean():.0%} (lower: {(r['epsActual'] < r['eps_gaap']).mean():.0%})")
    ex = r[r["symbol"] == "AAPL"].tail(4)
    if len(ex):
        print("\nApple's last four:\n")
        print(ex[["date", "period_end", "known_at", "epsActual", "epsEstimated", "eps_gaap"]].to_string(
            index=False, float_format=lambda v: f"{v:.2f}"))
    if NUMBER_NOTES:
        print(f"\nWhat to notice:\n{NUMBER_NOTES}")


# ===========================================================================
# STEP 4 - SURPRISES
# ===========================================================================
def surprises(a: pd.DataFrame) -> None:
    banner("STEP 4 - SURPRISES: HOW OFTEN DO COMPANIES BEAT THE ESTIMATE?")
    r = a[(a["date"] >= "2020-07-01") & a["epsActual"].notna() & a["epsEstimated"].notna()].copy()
    d = (r["epsActual"] - r["epsEstimated"]).round(4)
    r["result"] = np.select([d > 0, d < 0], ["beat", "miss"], "exactly met")
    t = r.groupby(r["date"].dt.year)["result"].value_counts(normalize=True).unstack()[["beat", "exactly met", "miss"]]
    t["announcements"] = r.groupby(r["date"].dt.year).size()
    print("EPS actual vs the consensus estimate, by year of the announcement:\n")
    print(t.to_string(formatters={"beat": "{:.0%}".format, "exactly met": "{:.0%}".format,
                                  "miss": "{:.0%}".format, "announcements": "{:,}".format}))
    rv = a[(a["date"] >= "2020-07-01") & a["revenueActual"].notna() & a["revenueEstimated"].notna()
           & (a["revenueEstimated"] > 0)]
    rs = rv["revenueActual"] / rv["revenueEstimated"] - 1
    print(f"\nRevenue: beat {(rs > 0).mean():.0%}, miss {(rs < 0).mean():.0%}; "
          f"median surprise {rs.median():+.1%}, middle 90%: {rs.quantile(0.05):+.1%} .. {rs.quantile(0.95):+.1%}")
    if SURPRISE_NOTES:
        print(f"\nWhat to notice:\n{SURPRISE_NOTES}")


# ===========================================================================
# STEP 5 - WHERE THE ESTIMATES GO WRONG
# ===========================================================================
def errors(a: pd.DataFrame, p: pd.DataFrame) -> None:
    banner("STEP 5 - WHERE THE ESTIMATES GO WRONG: EPS VS REVENUE, BY YEAR AND SECTOR")
    info = p.groupby("ticker").agg(mcap=("mcap", "median"), price=("price", "median"),
                                   sector=("sector", lambda s: s.mode().iat[0] if s.notna().any() else None))
    r = a[a["date"] >= "2020-07-01"].join(info, on="symbol")
    r = r[r["mcap"] > 2e9]          # mid and large: real analyst coverage, so big misses are suspicious
    r["revenue surprise"] = r["revenueActual"] / r["revenueEstimated"].where(r["revenueEstimated"] > 0) - 1
    r["EPS surprise / price"] = (r["epsActual"] - r["epsEstimated"]) / r["price"]
    off = pd.DataFrame({
        "revenue |surprise| > 30%": r.groupby(r["date"].dt.year)["revenue surprise"].apply(lambda s: (s.abs() > 0.3).mean()),
        "EPS |surprise| > 5% of price": r.groupby(r["date"].dt.year)["EPS surprise / price"].apply(lambda s: (s.abs() > 0.05).mean())})
    print("Companies worth $2B+ (median over the study): the share of announcements\n"
          "with an implausibly large surprise, by year:\n")
    print(off.to_string(float_format=lambda v: f"{v:.1%}"))
    sec = r.groupby("sector")["revenue surprise"].apply(lambda s: (s.abs() > 0.3).mean()).sort_values()
    print("\nRevenue |surprise| > 30%, by sector:\n")
    print(sec.to_string(float_format=lambda v: f"{v:.1%}"))
    ex = r[(r["revenue surprise"].abs() > 1) & (r["mcap"] > 1e10)].head(4)
    print("\nExamples (actual / estimate, $ billion):\n")
    for _, x in ex.iterrows():
        print(f"  {x['symbol']:5s} {x['date']:%Y-%m-%d}  actual {x['revenueActual'] / 1e9:6.2f}  "
              f"estimate {x['revenueEstimated'] / 1e9:6.2f}")
    q = r["EPS surprise / price"].quantile([0.01, 0.05, 0.5, 0.95, 0.99])
    print("\nEPS surprise / price, percentiles 1 / 5 / 50 / 95 / 99: "
          + " / ".join(f"{v:+.2%}" for v in q))
    if ERROR_NOTES:
        print(f"\nWhat to notice:\n{ERROR_NOTES}")


def main() -> None:
    a = load()
    p = pd.read_parquet(PANEL, columns=["ticker", "month", "eligible", "size_group", "mcap", "price", "sector"])
    coverage(a, p)
    s = pd.read_parquet(STATEMENTS, columns=["symbol", "kind", "date", "known_at", "known_imputed",
                                             "netIncome", "weightedAverageShsOut"])
    m = match_quarters(a, s)
    dates(m)
    numbers(m)
    surprises(a)
    errors(a, p)
    OUT.mkdir(parents=True, exist_ok=True)
    m.to_parquet(OUT / "announcements.parquet")


if __name__ == "__main__":
    main()
