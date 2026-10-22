"""
fundamentals.py  (P6.3b - financial statements, as they were known each month)
==============================================================================
Reads the cached FMP statements only - no API calls.

    python fundamentals.py

    STEP 1  Load every quarterly and annual statement, one company = one CIK
    STEP 2  Quarterly -> trailing twelve months (TTM)
    STEP 3  Each month-end: the newest numbers PUBLISHED BEFORE that day
    STEP 4  Checks: JPMorgan month by month, TTM vs annual, filing delays

The rule that fixes Phase 1's look-ahead: a statement counts from the first
month-end AFTER the SEC accepted it. JPMorgan's 2018 annual report was
accepted on 2019-02-26 at 16:57 - Kaggle used it from 2019-01-01, here it
counts from the end of February 2019.

One limit remains: FMP serves the LATEST version of each statement. When a
company later restated a quarter, we see the corrected numbers, not the ones
first published. The timing is point-in-time; the values are not quite.

Output: data/p6/fundamentals_monthly.parquet (gitignored).
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor

import download
import fmp
import numpy as np
import pandas as pd
import prices
import universe

OUT = universe.OUT
FIRST_MONTH = pd.Period("2019-01", "M")   # two years before the study, for look-backs
LAST_MONTH = prices.LAST_MONTH
STALE_MONTHS = 15        # newest statement older than this -> treat as no data
# 10-20% of FMP's acceptance times are PLACEHOLDERS: the period-end date
# itself (midnight, or 20:00 the day before after a time-zone shift) - no
# company files on the day its quarter ends. Using them would peek ~40 days
# ahead. Such a time is replaced by the SEC's LATEST deadline, the safe side:
# 45 days after a quarter, 90 after a fiscal year.
PLACEHOLDER_DAYS = 10
DEADLINE_DAYS = {"quarter": 45, "annual": 90}

# FLOW items happen over a period (revenue, profit, cash flows): a TTM value
# is the SUM of the last four quarters. STOCK items are a snapshot on the
# balance-sheet date (assets, debt, equity): take the latest quarter.
FLOW = {
    "income-statement": ["revenue", "grossProfit", "operatingIncome", "ebit", "ebitda",
                         "interestExpense", "incomeBeforeTax", "netIncome",
                         "researchAndDevelopmentExpenses", "sellingGeneralAndAdministrativeExpenses"],
    "cash-flow-statement": ["operatingCashFlow", "capitalExpenditure", "freeCashFlow",
                            "commonDividendsPaid", "commonStockRepurchased", "commonStockIssuance",
                            "stockBasedCompensation", "depreciationAndAmortization",
                            "acquisitionsNet"],
}
STOCK = {
    "income-statement": ["weightedAverageShsOut"],
    "balance-sheet-statement": ["totalAssets", "totalCurrentAssets", "totalCurrentLiabilities",
                                "cashAndShortTermInvestments", "inventory", "netReceivables",
                                "propertyPlantEquipmentNet", "goodwillAndIntangibleAssets",
                                "totalLiabilities", "totalDebt", "totalStockholdersEquity",
                                "retainedEarnings", "preferredStock", "minorityInterest"],
}
FLOW_FIELDS = [f for fields in FLOW.values() for f in fields]
STOCK_FIELDS = [f for fields in STOCK.values() for f in fields]
STATEMENTS = download.STATEMENTS


NOTES = (
    "  -> The point-in-time rule at work: JPMorgan's December 2025 year was\n"
    "     accepted on 2026-02-13, so January's month-end still uses the\n"
    "     September quarter and February's the full year.\n"
    "  -> Filing delays look right: median 39 days after a quarter, 59 after a\n"
    "     year (deadlines 40-45 and 60-90). But 10-20% of FMP's acceptance times\n"
    "     were placeholders equal to the period end; they now get the latest\n"
    "     deadline, so no statement is used before it could have been read.\n"
    "  -> 95% of study company-months use a TTM from quarterly reports - fresh\n"
    "     numbers, typically 3 months old, instead of an annual report up to\n"
    "     a year old.\n"
    "  -> TTM vs the annual report disagree by >10% for ~6% of company-years\n"
    "     (4.5% above $100M revenue). Mostly RESTATEMENTS: after a spin-off the\n"
    "     annual report is redone for continuing operations (WDC 2024: $6.3B\n"
    "     vs four quarters summing to $9.5B), the old quarters are not. Which\n"
    "     one investors saw at the time cannot be told from this data - left\n"
    "     as a known limit, not 'fixed'."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ===========================================================================
# STEP 1 - LOAD THE STATEMENTS
# ===========================================================================
def load_symbol(symbol: str) -> pd.DataFrame | None:
    """All of one symbol's statements: one row per (period type, period end).

    The three statements of a period are joined on its end date. Its
    'known_at' is the LATEST of their SEC acceptance times - a period is
    only fully known once every part of it has been filed.
    """
    parts = []
    for period, limit in (("quarter", download.QUARTER_LIMIT), ("annual", download.ANNUAL_LIMIT)):
        per_statement = []
        for st in STATEMENTS:
            params = {"symbol": symbol, "period": period, "limit": limit}
            if not fmp.cache_path(st, params).exists():       # never asked: no API call
                continue
            rows = fmp.get(st, **params) or []
            fields = FLOW.get(st, []) + STOCK.get(st, [])
            if not rows or not fields:
                continue
            d = pd.DataFrame(rows)
            keep = ["date", "acceptedDate"] + [f for f in fields if f in d.columns]
            d = d[keep].drop_duplicates("date")
            d = d.rename(columns={"acceptedDate": f"accepted_{st}"})
            per_statement.append(d.set_index("date"))
        if per_statement:
            p = pd.concat(per_statement, axis=1)
            accepted = p[[c for c in p.columns if c.startswith("accepted_")]]
            p["known_at"] = pd.to_datetime(accepted.stack(), errors="coerce").groupby(level=0).max()
            p = p.drop(columns=accepted.columns)
            p["kind"] = period
            parts.append(p.reset_index())
    if not parts:
        return None
    out = pd.concat(parts, ignore_index=True)
    out["date"] = pd.to_datetime(out["date"])
    out["symbol"] = symbol
    return out


def load_all() -> pd.DataFrame:
    banner("STEP 1 - LOAD EVERY QUARTERLY AND ANNUAL STATEMENT, ONE COMPANY = ONE CIK")
    symbols = pd.read_parquet(OUT / "universe.parquet")["symbol"].tolist()
    with ProcessPoolExecutor(max_workers=8) as pool:
        parts = [p for p in pool.map(load_symbol, symbols, chunksize=40) if p is not None]
    s = pd.concat(parts, ignore_index=True)
    for f in FLOW_FIELDS + STOCK_FIELDS:
        if f in s.columns:
            s[f] = pd.to_numeric(s[f], errors="coerce").astype(float)
    # Negative revenue is impossible. It appears when FMP derives Q4 as
    # "annual minus Q1-Q3" and the two disagree (SKYX 2021: -57,076).
    s.loc[s["revenue"] < 0, "revenue"] = np.nan
    # Placeholder acceptance times -> the SEC's latest deadline.
    placeholder = (s["known_at"] - s["date"]).dt.days < PLACEHOLDER_DAYS
    s["known_imputed"] = placeholder
    s.loc[placeholder, "known_at"] = s.loc[placeholder, "date"] + pd.to_timedelta(
        s.loc[placeholder, "kind"].map(DEADLINE_DAYS), unit="D")
    print(f"Acceptance times that were placeholders (replaced by the SEC deadline): "
          f"{placeholder.mean():.1%}")
    cik = prices.company_ids(s["symbol"].unique().tolist())
    s["cik"] = s["symbol"].map(cik)
    print(f"Statement periods loaded: {len(s):,} ({(s['kind'] == 'quarter').sum():,} quarterly, "
          f"{(s['kind'] == 'annual').sum():,} annual) for {s['symbol'].nunique():,} symbols")
    s = s[s["cik"].notna() & s["known_at"].notna()]
    # Several symbols of one CIK carry the same statements: keep one copy of
    # each (kind, period end) per company, the one filed first.
    s = s.sort_values("known_at").drop_duplicates(["cik", "kind", "date"])
    print(f"After one copy per company: {len(s):,} periods, {s['cik'].nunique():,} companies")
    lag = (s["known_at"] - s["date"]).dt.days
    for kind in ("quarter", "annual"):
        q = lag[s["kind"] == kind].quantile([0.1, 0.5, 0.9])
        print(f"  days from period end to SEC acceptance, {kind}: "
              f"10% {q[0.1]:.0f}, median {q[0.5]:.0f}, 90% {q[0.9]:.0f}")
    return s


# ===========================================================================
# STEP 2 - QUARTERLY -> TRAILING TWELVE MONTHS
# ===========================================================================
def trailing_twelve_months(s: pd.DataFrame) -> pd.DataFrame:
    """For each quarter: FLOW items = sum of this and the 3 quarters before.

    Only when the four really are consecutive: the newest and the oldest
    period ends must be about 9 months apart (270 days, give or take 25 -
    fiscal quarters end on different weekdays). Otherwise the TTM is blank
    and the annual statement fills in (STEP 3).
    """
    banner("STEP 2 - QUARTERLY -> TRAILING TWELVE MONTHS (TTM)")
    q = s[s["kind"] == "quarter"].sort_values(["cik", "date"]).copy()
    g = q.groupby("cik")
    span = (q["date"] - g["date"].shift(3)).dt.days
    four_in_a_row = span.between(270 - 25, 270 + 25)
    for f in FLOW_FIELDS:
        total = g[f].rolling(4, min_periods=4).sum().reset_index(level=0, drop=True)
        q[f] = total.where(four_in_a_row)
    # The TTM is known only once all four quarters are known.
    q["known_at"] = g["known_at"].cummax()
    print(f"Quarters: {len(q):,}; with a complete TTM: {four_in_a_row.mean():.1%}")
    return q


# ===========================================================================
# STEP 3 - EACH MONTH-END: THE NEWEST NUMBERS PUBLISHED BEFORE THAT DAY
# ===========================================================================
def as_of(records: pd.DataFrame, months: pd.DataFrame, label: str) -> pd.DataFrame:
    """For every (cik, month): the record with the newest period end among
    those the SEC accepted BEFORE the month-end date.

    Newest PERIOD, not newest filing: a late amendment to an old year must
    not replace a newer quarter. So, per company, a filing only counts if
    its period end is the newest seen so far (a running maximum).
    """
    r = records.sort_values(["cik", "known_at"]).copy()
    r = r[r["date"] >= r.groupby("cik")["date"].cummax()]
    r = r.sort_values("known_at")
    m = months.sort_values("month_end")
    # allow_exact_matches=False: filed ON the month-end date counts next month.
    out = pd.merge_asof(m, r, left_on="month_end", right_on="known_at", by="cik",
                        direction="backward", allow_exact_matches=False)
    return out.rename(columns={"date": f"period_{label}", "known_at": f"known_{label}"})


def point_in_time(s: pd.DataFrame, ttm: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - EACH MONTH-END: THE NEWEST NUMBERS PUBLISHED BEFORE THAT DAY")
    panel = pd.read_parquet(OUT / "monthly_prices.parquet", columns=["cik", "month"])
    months = panel[(panel["month"] >= FIRST_MONTH) & (panel["month"] <= LAST_MONTH)].copy()
    months["month_end"] = months["month"].dt.to_timestamp(how="end").dt.normalize()
    print(f"Company-months to fill: {len(months):,} ({FIRST_MONTH} to {LAST_MONTH})")

    fields = FLOW_FIELDS + STOCK_FIELDS
    quarterly = as_of(ttm[["cik", "date", "known_at"] + fields], months, "q")
    annual = as_of(s.loc[s["kind"] == "annual", ["cik", "date", "known_at"] + fields],
                   months[["cik", "month", "month_end"]], "a")
    both = quarterly.merge(annual, on=["cik", "month", "month_end"], suffixes=("", "_a"))

    # Use the quarterly record when it is at least as recent as the annual
    # one; for a FLOW item whose TTM is blank, the annual value fills in.
    q_newer = both["period_q"] >= both["period_a"].fillna(pd.Timestamp.min)
    out = both[["cik", "month"]].copy()
    for f in fields:
        out[f] = np.where(q_newer & both[f].notna(), both[f], both[f"{f}_a"])
    out["period_end"] = both["period_q"].where(q_newer, both["period_a"])
    out["known_at"] = both["known_q"].where(q_newer, both["known_a"])
    out["source"] = np.where(q_newer & both["netIncome"].notna(), "TTM",
                             np.where(both["period_a"].notna(), "annual", "none"))

    age = (both["month_end"] - out["period_end"]).dt.days / 30.44
    stale = age > STALE_MONTHS
    out.loc[stale, fields] = np.nan
    out.loc[stale | out["period_end"].isna(), "source"] = "none"
    out["age_months"] = age.where(~stale)
    study = out["month"] >= prices.STUDY_START
    print("\nWhere each study company-month's numbers come from:\n")
    print(out.loc[study, "source"].value_counts(normalize=True).map("{:.1%}".format).to_string())
    print(f"\n  months since the period ended, median: {out.loc[study, 'age_months'].median():.1f} "
          f"(stale > {STALE_MONTHS} months -> blank)")
    return out


# ===========================================================================
# STEP 4 - CHECKS
# ===========================================================================
def checks(s: pd.DataFrame, ttm: pd.DataFrame, out: pd.DataFrame) -> None:
    banner("STEP 4 - CHECKS")
    jpm = prices.company_ids(["JPM"])["JPM"]
    show = out[(out["cik"] == jpm) & out["month"].between(pd.Period("2025-11", "M"),
                                                          pd.Period("2026-06", "M"))]
    print("JPMorgan, month by month - which statement each month-end may use:\n")
    print(show[["month", "source", "period_end", "known_at", "netIncome", "totalAssets"]]
          .to_string(index=False, formatters={"netIncome": "{:,.0f}".format,
                                              "totalAssets": "{:,.0f}".format}))

    # TTM at a fiscal-year end should equal the annual report.
    a = s.loc[s["kind"] == "annual", ["cik", "date", "netIncome", "revenue", "operatingCashFlow"]]
    t = ttm[["cik", "date", "netIncome", "revenue", "operatingCashFlow"]]
    pair = a.merge(t, on=["cik", "date"], suffixes=("_annual", "_ttm")).dropna()
    print(f"\nTTM vs annual report, same fiscal year end ({len(pair):,} company-years):\n")
    for f in ("revenue", "netIncome", "operatingCashFlow"):
        rel = ((pair[f"{f}_ttm"] - pair[f"{f}_annual"]).abs()
               / pair[f"{f}_annual"].abs().clip(lower=1))
        print(f"  {f:<18} within 1%: {(rel < 0.01).mean():.1%}   within 10%: "
              f"{(rel < 0.10).mean():.1%}")


def main() -> None:
    s = load_all()
    s.to_parquet(OUT / "statements.parquet")
    ttm = trailing_twelve_months(s)
    out = point_in_time(s, ttm)
    checks(s, ttm, out)
    out.to_parquet(OUT / "fundamentals_monthly.parquet")
    print(f"\nSaved -> {OUT / 'fundamentals_monthly.parquet'}")
    print(f"\nWhat to notice:\n{NOTES}")


if __name__ == "__main__":
    main()
