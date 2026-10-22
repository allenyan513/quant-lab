"""
prices.py  (P6.3a - from daily prices to one row per company per month)
=======================================================================
Reads the cached FMP answers only - no API calls.

    python prices.py

    STEP 1  Daily -> monthly: month-end adjusted price, return, trading activity
    STEP 2  Market cap and actual share price, every month
    STEP 3  One series per company (CIK), not per ticker
    STEP 4  Delisting: the last month of a company that stopped trading
    STEP 5  Checks and cleaning: companies we know, data errors

Returns come from DIVIDEND-ADJUSTED prices, so they include dividends (the
Kaggle data had price changes only). Market cap comes from the quarterly
enterprise-values answers, carried forward month by month with the price.

Output: data/p6/monthly_prices.parquet (gitignored).
"""

from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import fmp
import numpy as np
import pandas as pd
import universe

OUT = universe.OUT
PRICE_DIR = fmp.CACHE / "historical-price-eod__dividend-adjusted"
EV_DIR = fmp.CACHE / "enterprise-values"
DATA_END = pd.Timestamp("2026-10-21")   # the day the prices were downloaded
FIRST_MONTH, LAST_MONTH = pd.Period("2003-01", "M"), pd.Period("2026-09", "M")

# Delisting (agreed with Allen): a company that stopped trading gets one more
# return in its last month. "Forced" delistings (it had collapsed - see
# delisting() for the rule) lose DELIST_FORCED, the -30% that Shumway (1997)
# found for performance delistings. The rest are treated as acquisitions,
# whose price had already converged to the offer: 0%.
DELIST_FORCED = -0.30
FORCED_PRICE = 1.0          # under $1: the exchanges' minimum price rule
FORCED_DROP = -0.50          # 6-month return at or below this
STALE_QUARTERS = 3           # market cap older than 3 quarters -> unknown
MAX_MARKET_CAP = 8e12        # above this a market cap is a data error (NVDA peaked ~$5.4T)
# A real large company trades a lot: Apple ~5% of its value a month, even
# Berkshire ~0.5%. P7 found penny stocks "worth" trillions that hardly trade
# (CLIS at $210 TRILLION, 78% of the value-weighted market in Oct 2021) -
# errors that equal weights had hidden. Above $10B, a market cap with less
# than 0.2% of it traded in the month is treated as unknown.
BIG_CAP, MIN_TURNOVER = 10e9, 0.002


# What to notice, written AFTER running (printed at the end).
NOTES = (
    "  -> One company, many symbols: 974 of 5,952 companies appear under more\n"
    "     than one. Overstock alone sat under BBBY, BYON and OSTK with IDENTICAL\n"
    "     prices - per ticker it would have been counted three times. And 801\n"
    "     'delistings' were really ticker changes (ABC -> COR) or reverse\n"
    "     mergers (ABIO -> ORKA). Identity must be the CIK.\n"
    "  -> The symbol that runs latest carries the truth: SIVBQ (SVB after the\n"
    "     failure, over the counter) holds the March 2023 crash, -99.7%; the\n"
    "     NASDAQ line SIVB stops at the halt price, -63%.\n"
    "  -> A placeholder CIK ('0000000000') once merged ~300 listings into one\n"
    "     'company' - found in P7's hand check. Listings without a real CIK now\n"
    "     keep their own id; bankrupt Q-tickers (EBIXQ) map to their original.\n"
    "  -> Ticker reuse still loses companies: the real Bed Bath & Beyond is\n"
    "     gone (BBBY now means Beyond Inc.), like Monsanto in 6.1.\n"
    "  -> Delistings in the study period (2021-01 to 2026-09): 1,686 among\n"
    "     ~4,500 companies a month, ~6.5% a year - a normal rate, unlike the ~0%\n"
    "     before 2020 that ruled those years out. 28% are classified forced.\n"
    "  -> Market caps that are too big to be true (a penny stock 'worth' $210\n"
    "     trillion) are rejected by size + trading activity - found only in\n"
    "     P7, when value weights exposed them.\n"
    "  -> 97% of study company-months have a market cap; returns include\n"
    "     dividends; ~3,900 company-months were blanked as data errors."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ===========================================================================
# STEP 1 - DAILY -> MONTHLY
# ===========================================================================
def price_files() -> dict[str, list[Path]]:
    """Cached price answers grouped by symbol (two time pieces each)."""
    by_symbol: dict[str, list[Path]] = {}
    for path in PRICE_DIR.glob("*.json"):
        symbol = json.loads(path.read_text())["request"].split("symbol=")[1].split("&")[0]
        by_symbol.setdefault(symbol, []).append(path)
    return by_symbol


def monthly_for(item: tuple[str, list[Path]]) -> pd.DataFrame | None:
    """One company's daily prices -> one row per calendar month."""
    symbol, paths = item
    rows = [r for p in paths for r in (json.loads(p.read_text())["data"] or [])]
    if not rows:
        return None
    d = pd.DataFrame(rows, columns=["date", "adjClose", "volume"])
    d["date"] = pd.to_datetime(d["date"])
    # A few answers hold absurd integers (bigger than int64) - data errors.
    # As floats they survive here and are flagged by the checks in 6.4.
    d["adjClose"] = pd.to_numeric(d["adjClose"], errors="coerce").astype(float)
    d["volume"] = pd.to_numeric(d["volume"], errors="coerce").astype(float)
    d = (d.dropna(subset=["adjClose"]).query("adjClose > 0")
          .drop_duplicates("date").sort_values("date"))
    if d.empty:
        return None
    d["month"] = d["date"].dt.to_period("M")
    d["dollar_volume"] = d["adjClose"] * d["volume"].fillna(0)
    m = d.groupby("month").agg(
        last_trade=("date", "last"), adj_close=("adjClose", "last"),
        trading_days=("date", "size"), zero_volume_days=("volume", lambda v: int((v == 0).sum())),
        dollar_volume=("dollar_volume", "sum"))
    # A return needs the PREVIOUS calendar month's price. A gap (a month with
    # no trades at all) leaves the next return blank instead of spreading a
    # multi-month move into one month.
    month_number = m.index.year * 12 + m.index.month
    consecutive = np.diff(month_number, prepend=-1) == 1
    m["ret"] = (m["adj_close"] / m["adj_close"].shift(1) - 1).where(consecutive)
    m["symbol"] = symbol
    return m.reset_index()


def daily_to_monthly() -> pd.DataFrame:
    banner("STEP 1 - DAILY -> MONTHLY: MONTH-END PRICE, RETURN, TRADING ACTIVITY")
    files = price_files()
    print(f"Cached price answers: {sum(len(v) for v in files.values()):,} files, "
          f"{len(files):,} companies")
    with ProcessPoolExecutor(max_workers=8) as pool:
        parts = [p for p in pool.map(monthly_for, files.items(), chunksize=50) if p is not None]
    m = pd.concat(parts, ignore_index=True)
    m = m[(m["month"] >= FIRST_MONTH) & (m["month"] <= LAST_MONTH)]
    print(f"Companies with at least one price: {m['symbol'].nunique():,}")
    print(f"Company-months: {len(m):,}  ({FIRST_MONTH} to {LAST_MONTH})")
    gaps = m["ret"].isna() & m.groupby("symbol").cumcount().gt(0)
    print(f"Months whose return is blank because the month before had no trades: "
          f"{gaps.sum():,} ({gaps.mean():.2%})")
    return m


# ===========================================================================
# STEP 2 - MARKET CAP AND ACTUAL SHARE PRICE, EVERY MONTH
# ===========================================================================
def quarterly_caps() -> pd.DataFrame:
    """enterprise-values answers: one row per company per fiscal quarter end."""
    rows = []
    for path in EV_DIR.glob("*.json"):
        for r in json.loads(path.read_text())["data"] or []:
            rows.append((r["symbol"], r["date"], r.get("stockPrice"), r.get("marketCapitalization")))
    q = pd.DataFrame(rows, columns=["symbol", "q_date", "q_price", "q_mcap"])
    q["q_date"] = pd.to_datetime(q["q_date"])
    for c in ("q_price", "q_mcap"):
        q[c] = pd.to_numeric(q[c], errors="coerce").astype(float)
    bad = ~((q["q_price"] > 0) & (q["q_mcap"] > 0) & (q["q_mcap"] < MAX_MARKET_CAP))
    q.loc[bad, ["q_price", "q_mcap"]] = np.nan
    return q.dropna().drop_duplicates(["symbol", "q_date"])


def market_cap(m: pd.DataFrame) -> pd.DataFrame:
    """Each month: the latest quarter-end market cap, moved with the price.

        mcap(month) = mcap(quarter end) x adj_close(month) / adj_close(quarter-end month)

    A split changes the share count and the price in opposite directions and
    leaves market cap alone, and adjusted prices are already split-adjusted -
    so the ratio is right across splits. (It drifts slightly by dividends,
    and misses new shares issued since the quarter.) The actual share price
    is carried the same way; that one IS thrown off by a split in between,
    which matters only for the $1 / $5 filters.
    """
    banner("STEP 2 - MARKET CAP AND ACTUAL SHARE PRICE, EVERY MONTH")
    q = quarterly_caps()
    print(f"Quarterly market caps: {len(q):,} rows for {q['symbol'].nunique():,} companies")
    q["month"] = q["q_date"].dt.to_period("M")
    q = q.merge(m[["symbol", "month", "adj_close"]].rename(columns={"adj_close": "q_adj"}),
                on=["symbol", "month"], how="inner")
    q = q.sort_values("q_date")

    # For every company-month, the latest quarter end on or before it.
    m = m.copy()
    m["month_end"] = m["month"].dt.to_timestamp(how="end").dt.normalize()
    m = pd.merge_asof(m.sort_values("month_end"), q[["symbol", "q_date", "q_price", "q_mcap", "q_adj"]],
                      left_on="month_end", right_on="q_date", by="symbol", direction="backward")
    age = (m["month_end"] - m["q_date"]).dt.days
    fresh = age <= STALE_QUARTERS * 92
    growth = m["adj_close"] / m["q_adj"]
    m["mcap"] = (m["q_mcap"] * growth).where(fresh)
    m["price"] = (m["q_price"] * growth).where(fresh)
    # Sanity: the carried-forward value can blow up with a bad price, and
    # FMP's own quarterly value can be wrong. See BIG_CAP above.
    turnover = m["dollar_volume"] / m["mcap"]
    bad = (m["mcap"] > MAX_MARKET_CAP) | ((m["mcap"] > BIG_CAP) & (turnover < MIN_TURNOVER))
    print(f"Market caps rejected as implausible (over ${MAX_MARKET_CAP / 1e12:.0f}T, or over "
          f"${BIG_CAP / 1e9:.0f}B with < {MIN_TURNOVER:.1%} traded): {bad.sum():,} company-months, "
          f"{m.loc[bad, 'symbol'].nunique():,} symbols")
    m.loc[bad, ["mcap", "price"]] = np.nan
    known = m["mcap"].notna()
    print(f"Company-months with a market cap: {known.sum():,} of {len(m):,} ({known.mean():.1%})")
    print("  missing because no quarter is recent enough (or none at all): "
          f"{(~known).sum():,}")
    return m.drop(columns=["q_date", "q_price", "q_mcap", "q_adj"]).sort_values(["symbol", "month"])


# ===========================================================================
# STEP 3 - ONE SERIES PER COMPANY
# ===========================================================================
def company_ids(symbols: list[str]) -> pd.Series:
    """symbol -> CIK. From the profile, or else from the cached financial
    statements (an old company's profile often has no CIK). Cache only: a
    symbol whose statements were never downloaded stays without one."""
    prof = pd.read_parquet(OUT / "universe.parquet").set_index("symbol")["cik"]
    cik = prof.reindex(symbols)
    for symbol in cik.index[cik.isna()]:
        params = {"symbol": symbol, "period": "annual", "limit": 25}
        if fmp.cache_path("income-statement", params).exists():
            rows = fmp.get("income-statement", **params) or []
            found = next((r["cik"] for r in rows if r.get("cik")), None)
            cik[symbol] = found
    # An all-zero CIK is a placeholder, not an id: two such companies would
    # be MERGED into one (P7 spotted "0000000000" in a hand check). A company
    # without a real CIK keeps its own id, "SYM-<symbol>" - not merged, and
    # not dropped either.
    fake = cik.isna() | cik.astype(str).str.fullmatch(r"0*")
    # After a bankruptcy the ticker gains a Q (EBIX -> EBIXQ), often without
    # a CIK in FMP - it is the SAME company, like SIVB -> SIVBQ.
    real = prof.where(~prof.astype(str).str.fullmatch(r"0*"))
    for symbol in cik.index[fake]:
        base = symbol[:-1] if symbol.endswith("Q") else None
        if base and pd.notna(real.get(base)):
            cik[symbol] = real[base]
    fake = cik.isna() | cik.astype(str).str.fullmatch(r"0*")
    cik[fake] = "SYM-" + cik.index[fake]
    return cik


def one_per_company(m: pd.DataFrame) -> pd.DataFrame:
    """Each company (CIK), each month: keep ONE listing - the most traded.

    One company can show up under several symbols: a ticker change
    (AmerisourceBergen ABC -> Cencora COR), a reverse merger (ABIO -> ORKA),
    share classes (GOOGL / GOOG), or its own warrants and units that slipped
    through the name filter (ACDCW). Counting each as a separate stock would
    double count it - and the OLD ticker's end would look like a delisting.
    Which listing? Rank each company's symbols ONCE, then each month use the
    best-ranked symbol that has a price that month:
      1. the one whose prices run LATEST. A renamed or bankrupt company's
         newest symbol usually carries its whole history (FMP copies it):
         SIVBQ, SVB's over-the-counter line after the failure, holds the
         real March 2023 crash to $0.91 (-99.7%), while SIVB itself stops
         at the halt price of $106.
      2. then the highest TOTAL dollar volume (GOOGL vs GOOG: one, always -
         not flipping between them month by month).
    Every return is computed inside ONE symbol's own price series, so a
    switch of symbol never mixes two price scales.
    """
    banner("STEP 3 - ONE SERIES PER COMPANY (CIK), NOT PER TICKER")
    cik = company_ids(m["symbol"].unique().tolist())
    m = m.assign(cik=m["symbol"].map(cik))
    no_cik = m["cik"].str.startswith("SYM-")
    print(f"Listings with prices: {m['symbol'].nunique():,}; without a real CIK (kept under "
          f"their own symbol): {m.loc[no_cik, 'symbol'].nunique():,}")
    multi = m.groupby("cik")["symbol"].nunique()
    print(f"Companies (CIKs): {len(multi):,} - of which {(multi > 1).sum():,} trade under more "
          f"than one symbol at some point")
    rank = (m.groupby(["cik", "symbol"])
              .agg(runs_to=("month", "max"), total_volume=("dollar_volume", "sum"))
              .sort_values(["runs_to", "total_volume"], ascending=False)
              .groupby(level="cik").cumcount().rename("rank"))
    m = m.merge(rank.reset_index(), on=["cik", "symbol"])
    m = (m.sort_values(["cik", "month", "rank"])
          .drop_duplicates(["cik", "month"]).drop(columns="rank"))
    for example in ("COR", "ORKA", "GOOGL"):      # a ticker change, a reverse merger, two classes
        c = cik.get(example)
        rows = m[m["cik"] == c]
        if not rows.empty:
            changes = rows.loc[rows["symbol"] != rows["symbol"].shift(), ["month", "symbol"]]
            print(f"  e.g. {example} (CIK {c}): kept " +
                  ", then ".join(f"{sym} from {mo}" for mo, sym in changes.to_numpy()))
    print(f"Company-months after keeping one listing each: {len(m):,}")
    return m


# ===========================================================================
# STEP 4 - DELISTING
# ===========================================================================
def delisting(m: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 4 - DELISTING: THE LAST MONTH OF A COMPANY THAT STOPPED TRADING")
    prof = pd.read_parquet(OUT / "universe.parquet").set_index("symbol")
    still = prof["isActivelyTrading"].fillna(False).astype(bool)
    last = m.sort_values("month").groupby("cik").tail(1).set_index("cik")
    # Stopped: the company's LAST listing no longer trades AND its prices end
    # before the last complete month. A ticker change is no longer a stop -
    # the company goes on under the new symbol.
    gone = ~last["symbol"].map(still).fillna(False).astype(bool)
    stopped = last[gone & (last["month"] < LAST_MONTH)]
    print(f"Companies whose prices stop before {LAST_MONTH}: {len(stopped):,} "
          f"(of {len(last):,} companies)")

    # 6 CALENDAR months back - not 6 rows: with a gap in trading, 6 rows
    # back would reach further into the past.
    back = m[["cik", "month", "adj_close"]].rename(columns={"adj_close": "adj_6m_ago"})
    back["month"] = back["month"] + 6
    m = m.merge(back, on=["cik", "month"], how="left")
    m["ret_6m"] = m["adj_close"] / m["adj_6m_ago"] - 1
    m = m.drop(columns="adj_6m_ago")
    end = m.merge(stopped[["month"]].reset_index(), on=["cik", "month"]).set_index("cik")

    # Forced or acquisition? The stops split into two groups (see the table
    # printed in the 6.3a discussion): collapsed companies, and companies
    # bought near their highs (Twitter +10%, Activision +23% over 6 months).
    # Forced = down 50%+ in the last 6 months (catches SVB at $106: -68%),
    # OR a price under $1 (the exchanges' minimum price rule).
    forced = (end["ret_6m"] <= FORCED_DROP) | (end["price"] < FORCED_PRICE)
    kind = pd.Series("acquisition", index=end.index).where(~forced, "forced")
    print(f"\nClassified (forced = 6-month return <= {FORCED_DROP:.0%} OR price under "
          f"${FORCED_PRICE:.0f}):\n")
    print(kind.value_counts().to_string())
    print("\nBy year of the last trade:\n")
    print(pd.crosstab(end["month"].dt.year, kind).to_string())

    marks = pd.DataFrame({"cik": kind.index, "month": end.loc[kind.index, "month"].to_numpy(),
                          "delist": kind.to_numpy()})
    m = m.merge(marks, on=["cik", "month"], how="left")
    m["delist"] = m["delist"].fillna("")
    # The last month's return: last month-end to the last trade, compounded
    # with the delisting return. ret_all30 = the sensitivity version where
    # EVERY stop loses 30%.
    hit = m["delist"] == "forced"
    m["ret_final"] = np.where(hit, (1 + m["ret"]) * (1 + DELIST_FORCED) - 1, m["ret"])
    m["ret_all30"] = np.where(m["delist"] != "", (1 + m["ret"]) * (1 + DELIST_FORCED) - 1, m["ret"])
    return m


# ===========================================================================
# STEP 5 - CHECKS AND CLEANING
# ===========================================================================
# The study runs 2021-01 to 2026-09 (Allen's choice: before 2021, FMP is
# missing most of the companies that died - their yearly exit rate is ~0%).
# Earlier months stay in the table for look-backs such as 12-month momentum.
STUDY_START = pd.Period("2021-01", "M")
ABSURD_PRICE = 5e6     # adjusted price per share above this = data error
SPIKE_UP, SPIKE_DOWN = 3.0, -0.75   # +300% then -75% next month = a glitch
MONTHLY_CAP = 10.0     # any remaining month above +1,000% counts as +1,000%

KNOWN_ENDINGS = {
    "TWTR": "taken private at $54.20, Oct 2022 -> acquisition",
    "ATVI": "bought by Microsoft, Oct 2023 -> acquisition",
    "SIVB": "bank failure, Mar 2023 -> forced",
    "FRC": "bank failure, May 2023 -> forced",
    "BBBY": "ticker now belongs to Beyond Inc. (ex-Overstock): the real Bed Bath & Beyond is lost",
    "AAPL": "still trading",
}


def clean(m: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 5 - CHECKS AND CLEANING")
    m = m.sort_values(["cik", "month"]).reset_index(drop=True)   # shift() below needs this order
    print("Companies we know the ending of:\n")
    ciks = company_ids(list(KNOWN_ENDINGS))
    for symbol, story in KNOWN_ENDINGS.items():
        rows = m[m["cik"] == ciks.get(symbol)]
        if rows.empty:
            print(f"  {symbol:<5} NOT in the table ({story})")
            continue
        last = rows.iloc[-1]
        worst = rows.loc[rows["ret"].idxmin()] if rows["ret"].notna().any() else None
        price = f"${last['price']:.2f}" if pd.notna(last["price"]) else "price ?"
        print(f"  {symbol:<5} company's last month {last['month']} (as {last['symbol']}), {price}, "
              f"classified '{last['delist'] or '-'}'; worst month {worst['month']} "
              f"{worst['ret']:+.1%} | truth: {story}")

    # Data errors. A glitch shows up as an absurd price, or a huge jump
    # immediately undone (a wrong print for one month).
    absurd = m["adj_close"] > ABSURD_PRICE
    nxt = m.groupby("cik")["ret"].shift(-1)
    spike = (m["ret"] > SPIKE_UP) & (nxt < SPIKE_DOWN)
    glitch = absurd | spike | spike.groupby(m["cik"]).shift(1, fill_value=False)
    print(f"\nData errors set to blank: {glitch.sum():,} company-months "
          f"({absurd.sum():,} with an absurd price, {spike.sum():,} jumps undone next month)")
    for col in ("ret", "ret_final", "ret_all30"):
        m[col] = m[col].where(~glitch).clip(upper=MONTHLY_CAP)

    study = m[m["month"] >= STUDY_START]
    r = study["ret_final"].dropna()
    print(f"\nIn the study period ({STUDY_START} to {LAST_MONTH}): {len(study):,} company-months, "
          f"{study['cik'].nunique():,} companies")
    print("  monthly return percentiles: "
          + ", ".join(f"{q:.1%} {v:+.1%}" for q, v in r.quantile([.001, .01, .5, .99, .999]).items()))
    print(f"  months above +1,000% after cleaning (capped): {(m.loc[study.index, 'ret'] >= MONTHLY_CAP).sum():,}")
    print(f"  with a market cap: {study['mcap'].notna().mean():.1%}, with a price: "
          f"{study['price'].notna().mean():.1%}")
    m["glitch"] = glitch
    return m


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    step1 = OUT / "monthly_step1.parquet"
    if step1.exists():
        m = pd.read_parquet(step1)
        print(f"STEP 1 read from {step1.name} (delete it to rebuild)")
    else:
        m = daily_to_monthly()
        m.to_parquet(step1)
    m = market_cap(m)
    m = one_per_company(m)
    m = delisting(m)
    m = clean(m)
    m.to_parquet(OUT / "monthly_prices.parquet")
    print(f"\nSaved -> {OUT / 'monthly_prices.parquet'}")
    print(f"\nWhat to notice:\n{NOTES}")


if __name__ == "__main__":
    main()
