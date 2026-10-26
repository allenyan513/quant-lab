"""
panel.py  (P6.3c - the monthly panel: prices + point-in-time fundamentals)
=========================================================================
Joins 6.3a (prices.py) and 6.3b (fundamentals.py) into ONE table - the
"clean version" of the Kaggle data: one row per company per month-end.

    python panel.py

    STEP 1  Join prices and fundamentals; sector; next month's return
    STEP 2  Factors, built like P2's, from numbers known at each month-end
    STEP 3  Flags: study period, price floors, size groups, eligible
    STEP 4  Checks: coverage, a few known companies

Output: data/p6/monthly_panel.parquet (gitignored). Its first columns match
what p07-price-factors/momentum.py reads: date, symbol, ret, mcap, nyse.
NOTE: `symbol` holds the company's CIK - an id that survives ticker changes
(AmerisourceBergen ABC -> Cencora COR), which a 12-month look-back needs.
The ticker of the month is in `ticker`.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import prices
import universe

OUT = universe.OUT
STUDY_START = prices.STUDY_START
FIRST_MONTH = pd.Period("2019-01", "M")      # look-backs reach two years before the study
# Size groups by market cap in dollars (the usual cut-offs).
SIZE_GROUPS = [(0, "micro (< $300M)"), (300e6, "small ($300M-2B)"),
               (2e9, "mid ($2-10B)"), (10e9, "large (> $10B)")]


NOTES = (
    "  -> The clean Kaggle: ~4,000 eligible companies EVERY MONTH (Kaggle had\n"
    "     ~4,000 a YEAR), 69 months, dead companies included, fundamentals as\n"
    "     known at each month-end, returns with dividends and delistings.\n"
    "  -> Spot checks match the real market: Apple Dec 2024 at $250.42, market\n"
    "     cap $3.78T, TTM net income $93.7B (its FY2024 report, out Nov 1) and\n"
    "     next month -5.8%; JPMorgan $239.71, +12.1% in Jan 2025; SVB's last\n"
    "     normal month (Feb 2023) is eligible and its next month is -99.7%.\n"
    "  -> 'Eligible' (price >= $1, market cap, sector, next return, no data\n"
    "     error) keeps 84.1% of study company-months. Micro-caps under $300M\n"
    "     are 31% of them - P5 showed they can carry a whole result, so every\n"
    "     study should also report results without them.\n"
    "  -> Sector and NYSE membership are TODAY's (FMP has no history) - an\n"
    "     approximation for the few companies that moved."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def ratio(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
    """numerator / denominator, only where the denominator is POSITIVE (as in P2)."""
    return numerator / denominator.where(denominator > 0)


def months_back(table: pd.DataFrame, columns: list[str], n: int) -> pd.DataFrame:
    """The same company's values n CALENDAR months earlier (blank if none)."""
    past = table[["cik", "month"] + columns].copy()
    past["month"] = past["month"] + n
    return table[["cik", "month"]].merge(past, on=["cik", "month"], how="left")[columns]


# ===========================================================================
# STEP 1 - JOIN
# ===========================================================================
def join() -> pd.DataFrame:
    banner("STEP 1 - JOIN PRICES AND FUNDAMENTALS; SECTOR; NEXT MONTH'S RETURN")
    px = pd.read_parquet(OUT / "monthly_prices.parquet")
    px = px[px["month"] >= FIRST_MONTH]
    fu = pd.read_parquet(OUT / "fundamentals_monthly.parquet")
    p = px.merge(fu, on=["cik", "month"], how="left")
    print(f"Company-months: {len(p):,} ({FIRST_MONTH} to {p['month'].max()}); "
          f"with fundamentals: {p['source'].isin(['TTM', 'annual']).mean():.1%}")

    # Sector and exchange: from the profile of the month's ticker, or of any
    # other ticker of the same company. (Today's values - FMP has no history.)
    prof = pd.read_parquet(OUT / "universe.parquet")[["symbol", "cik", "sector", "industry", "exchange"]]
    by_symbol = prof.set_index("symbol")
    by_cik = prof.dropna(subset=["sector"]).drop_duplicates("cik").set_index("cik")
    for col in ("sector", "industry", "exchange"):
        p[col] = p["symbol"].map(by_symbol[col]).fillna(p["cik"].map(by_cik[col]))
    print(f"  with a sector: {p['sector'].notna().mean():.1%}")

    # The target: NEXT calendar month's return, delisting return included.
    nxt = p[["cik", "month", "ret_final", "ret_all30"]].copy()
    nxt["month"] = nxt["month"] - 1
    p = p.merge(nxt.rename(columns={"ret_final": "ret_next", "ret_all30": "ret_next_all30"}),
                on=["cik", "month"], how="left")
    print(f"  with next month's return: {p['ret_next'].notna().mean():.1%}")
    return p


# ===========================================================================
# STEP 2 - FACTORS
# ===========================================================================
def factors(p: pd.DataFrame) -> pd.DataFrame:
    """P2's definitions, fed with trailing-twelve-month numbers known at the
    month-end and that month-end's market cap. Raw values - P2's direction
    (+1 / -1) is applied at analysis time."""
    banner("STEP 2 - FACTORS, BUILT LIKE P2'S, FROM NUMBERS KNOWN AT EACH MONTH-END")
    f = pd.DataFrame(index=p.index)
    assets = p["totalAssets"].where(p["totalAssets"] > 0)
    equity_pos = p["totalStockholdersEquity"].where(p["totalStockholdersEquity"] > 0)

    # The six core factors carried from P4.
    f["return_on_capital"] = ratio(p["operatingIncome"], p["totalAssets"] - p["totalCurrentLiabilities"])
    f["earnings_yield"] = ratio(p["netIncome"], p["mcap"])
    f["fcf_margin"] = ratio(p["freeCashFlow"], p["revenue"])
    f["altman_z"] = (1.2 * (p["totalCurrentAssets"] - p["totalCurrentLiabilities"]) / assets
                     + 1.4 * p["retainedEarnings"] / assets
                     + 3.3 * p["ebit"] / assets
                     + 0.6 * ratio(p["mcap"], p["totalLiabilities"])
                     + 1.0 * p["revenue"] / assets)
    shares_before = months_back(p, ["weightedAverageShsOut"], 12)["weightedAverageShsOut"]
    f["share_issuance"] = ratio(p["weightedAverageShsOut"], shares_before) - 1
    f["dividend_yield"] = ratio(-p["commonDividendsPaid"], p["mcap"])   # paid = outflow (negative)

    # A few more from P2/P3, for comparison.
    f["profitable"] = (p["netIncome"] > 0).astype(float).where(p["netIncome"].notna())
    f["roa"] = p["netIncome"] / assets
    f["gross_profitability"] = p["grossProfit"] / assets
    f["book_to_market"] = equity_pos / p["mcap"].where(p["mcap"] > 0)
    f["sales_to_price"] = ratio(p["revenue"], p["mcap"])
    assets_before = months_back(p, ["totalAssets"], 12)["totalAssets"]
    f["asset_growth"] = ratio(p["totalAssets"], assets_before) - 1
    f["leverage"] = ratio(p["totalAssets"], p["totalStockholdersEquity"])
    f["size"] = np.log(p["mcap"].where(p["mcap"] > 0))

    # Price factors: 12-1 momentum (t-12 to t-1, skipping this month) and
    # the 1-month return (short-term reversal).
    adj = months_back(p, ["adj_close"], 1)["adj_close"]
    adj12 = months_back(p, ["adj_close"], 12)["adj_close"]
    f["momentum_12_1"] = adj / adj12 - 1
    f["reversal_1m"] = p["ret"]
    f = f.replace([np.inf, -np.inf], np.nan)

    study = p["month"] >= STUDY_START
    print("Share of study company-months with each factor, and its median:\n")
    show = pd.DataFrame({"filled": f[study].notna().mean(), "median": f[study].median()})
    print(show.to_string(formatters={"filled": "{:.1%}".format, "median": "{:+.3f}".format}))
    return pd.concat([p, f], axis=1)


# ===========================================================================
# STEP 3 - FLAGS
# ===========================================================================
def flags(p: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - FLAGS: STUDY PERIOD, PRICE FLOORS, SIZE GROUPS, ELIGIBLE")
    p["in_study"] = p["month"] >= STUDY_START
    p["price_1"] = p["price"] >= 1
    p["price_5"] = p["price"] >= 5
    edges = [g[0] for g in SIZE_GROUPS] + [np.inf]
    p["size_group"] = pd.cut(p["mcap"], edges, labels=[g[1] for g in SIZE_GROUPS], right=False)
    # The default sample for analysis. Everything else stays in the table, so
    # a study can always widen it (and compare).
    p["eligible"] = (p["in_study"] & p["price_1"] & p["mcap"].notna() & p["sector"].notna()
                     & p["ret_next"].notna() & ~p["glitch"])
    e = p[p["in_study"]]
    print(f"Study company-months: {len(e):,}")
    steps = [("price >= $1", e["price_1"]), ("has market cap", e["mcap"].notna()),
             ("has a sector", e["sector"].notna()), ("has next month's return", e["ret_next"].notna()),
             ("not a data error", ~e["glitch"])]
    keep = pd.Series(True, index=e.index)
    for name, rule in steps:
        keep &= rule
        print(f"  ... and {name:<24} {keep.sum():>9,}  ({keep.mean():.1%})")
    per_month = p[p["eligible"]].groupby("month").size()
    print(f"\nEligible companies per month: {per_month.min():,} to {per_month.max():,} "
          f"(median {per_month.median():,.0f})")
    print("\nEligible company-months by size group:\n")
    print(p.loc[p["eligible"], "size_group"].value_counts(normalize=True).sort_index()
          .map("{:.1%}".format).to_string())
    print(f"\n  price >= $5 as well: {p.loc[p['eligible'], 'price_5'].mean():.1%} of eligible")
    return p


# ===========================================================================
# STEP 4 - CHECKS
# ===========================================================================
def checks(p: pd.DataFrame) -> None:
    banner("STEP 4 - CHECKS: A FEW KNOWN COMPANIES")
    ids = prices.company_ids(["AAPL", "JPM", "SIVB"])
    cols = ["ticker", "month", "price", "mcap", "netIncome", "earnings_yield", "return_on_capital",
            "momentum_12_1", "ret_next", "eligible"]
    for name, month in [("AAPL", "2024-12"), ("JPM", "2024-12"), ("SIVB", "2023-02")]:
        row = p[(p["cik"] == ids[name]) & (p["month"] == pd.Period(month, "M"))]
        print(row[cols].to_string(index=False, formatters={
            "price": "{:.2f}".format, "mcap": "{:,.0f}".format, "netIncome": "{:,.0f}".format,
            "earnings_yield": "{:+.3f}".format, "return_on_capital": "{:+.3f}".format,
            "momentum_12_1": "{:+.2f}".format, "ret_next": "{:+.3f}".format}), "\n")


def main() -> None:
    p = join()
    p = factors(p)
    p = flags(p)
    p = p.rename(columns={"symbol": "ticker"})
    p.insert(0, "date", p["month"].dt.to_timestamp(how="end").dt.normalize())
    p.insert(1, "symbol", p["cik"])                       # stable id: see the module note
    p["ret"] = p["ret_final"]                            # this month's return, delisting included
    p["nyse"] = p["exchange"] == "NYSE"                  # TODAY's exchange: an approximation
    checks(p)
    p.to_parquet(OUT / "monthly_panel.parquet")
    print(f"Saved -> {OUT / 'monthly_panel.parquet'}  ({len(p):,} rows, {p.shape[1]} columns)")
    print(f"\nWhat to notice:\n{NOTES}")


if __name__ == "__main__":
    main()
