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
SPLIT_DIR = fmp.CACHE / "splits"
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
QUARTER_PRICE_DAYS = 10      # a quarter end's price: the nearest close, at most 10 days away
MAX_MARKET_CAP = 8e12        # above this a market cap is a data error (NVDA peaked ~$5.4T)
# Share counts across splits (see todays_shares): going against the prior at
# a split costs as much as a 2x jump in the share count; changing how a split
# is treated from one quarter to the next, as much as a 4x jump.
PRIOR_COST, SWITCH_COST = np.log(2), np.log(4)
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
    "     dividends; ~3,900 company-months were blanked as data errors.\n"
    "  -> Found in P11: FMP's quarterly 'actual' price is split-ADJUSTED and its\n"
    "     share count often is not - Hyzon, before a 1:50, was 'worth' $61B.\n"
    "     With the split history, 20,678 quarters (727 symbols) were re-based;\n"
    "     the $1 filter now uses the real price, which drops ~12,300 penny\n"
    "     company-months that were eligible before."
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


def daily_for(paths: list[Path]) -> pd.DataFrame:
    """One company's cached daily prices: date, adjClose, volume."""
    rows = [r for p in paths for r in (json.loads(p.read_text())["data"] or [])]
    d = pd.DataFrame(rows, columns=["date", "adjClose", "volume"])
    d["date"] = pd.to_datetime(d["date"])
    # A few answers hold absurd integers (bigger than int64) - data errors.
    # As floats they survive here and are flagged by the checks in 6.4.
    d["adjClose"] = pd.to_numeric(d["adjClose"], errors="coerce").astype(float)
    d["volume"] = pd.to_numeric(d["volume"], errors="coerce").astype(float)
    return (d.dropna(subset=["adjClose"]).query("adjClose > 0")
             .drop_duplicates("date").sort_values("date"))


def monthly_for(item: tuple[str, list[Path]]) -> pd.DataFrame | None:
    """One company's daily prices -> one row per calendar month."""
    symbol, paths = item
    d = daily_for(paths)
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
def prices_on(item: tuple[str, list[Path], np.ndarray]) -> tuple[str, np.ndarray]:
    """One company's adjusted close at the session nearest each date (the
    earlier one on a tie) - the day enterprise-values takes its stockPrice
    from: a Saturday quarter end gets Friday's close, a Sunday one Monday's
    (NVDA, every quarter)."""
    symbol, paths, dates = item
    d = daily_for(paths)
    out = np.full(len(dates), np.nan)
    if d.empty:
        return symbol, out
    v = d["date"].to_numpy(dtype="datetime64[ns]")
    after = np.searchsorted(v, dates, "left")                   # first session on or after
    before = np.where((after < len(v)) & (v[np.minimum(after, len(v) - 1)] == dates), after, after - 1)
    gap_b = np.where(before >= 0, dates - v[np.maximum(before, 0)], np.timedelta64(10**4, "D"))
    gap_a = np.where(after < len(v), v[np.minimum(after, len(v) - 1)] - dates, np.timedelta64(10**4, "D"))
    i = np.where(gap_b <= gap_a, before, after)
    ok = np.minimum(gap_b, gap_a) <= np.timedelta64(QUARTER_PRICE_DAYS, "D")
    out[ok] = d["adjClose"].to_numpy()[i[ok]]
    return symbol, out


def quarter_date_prices(q: pd.DataFrame) -> pd.Series:
    """The adjusted close at each quarter end (q: symbol, q_date), from the
    same cached daily prices as STEP 1."""
    files = price_files()
    work = [(sym, files[sym], g["q_date"].to_numpy(dtype="datetime64[ns]"))
            for sym, g in q.groupby("symbol") if sym in files]
    index = {sym: g.index for sym, g in q.groupby("symbol")}
    out = pd.Series(np.nan, index=q.index)
    with ProcessPoolExecutor(max_workers=8) as pool:
        for sym, px in pool.map(prices_on, work, chunksize=50):
            out.loc[index[sym]] = px
    print(f"Quarter ends with a close at most {QUARTER_PRICE_DAYS} days away: "
          f"{out.notna().sum():,} of {len(q):,}")
    return out


def split_history() -> pd.DataFrame:
    """splits answers: symbol, date, ratio = new shares per old (4:1 -> 4, 1:50 -> 0.02)."""
    rows = []
    for path in SPLIT_DIR.glob("*.json"):
        for r in json.loads(path.read_text())["data"] or []:
            rows.append((r["symbol"], r["date"], r.get("numerator"), r.get("denominator")))
    s = pd.DataFrame(rows, columns=["symbol", "date", "num", "den"])
    s["date"] = pd.to_datetime(s["date"])
    s["ratio"] = pd.to_numeric(s["num"], errors="coerce") / pd.to_numeric(s["den"], errors="coerce")
    s = s[np.isfinite(s["ratio"]) & (s["ratio"] > 0) & (s["ratio"] != 1)]
    return s.drop_duplicates(["symbol", "date"]).sort_values(["symbol", "date"])[["symbol", "date", "ratio"]]


def later_splits(keys: pd.DataFrame, splits: pd.DataFrame, on: str) -> pd.Series:
    """For each (symbol, date `on`): the product of the ratios of that symbol's
    splits AFTER the date - what turns an actual price then into today's
    split-adjusted one (adjusted = actual / product)."""
    s = splits.copy()
    s["after"] = s.iloc[::-1].groupby("symbol")["ratio"].cumprod()   # this split and all later ones
    k = keys[["symbol", on]].reset_index().sort_values(on)
    k = pd.merge_asof(k, s[["symbol", "date", "after"]].sort_values("date"), left_on=on,
                      right_on="date", by="symbol", direction="forward", allow_exact_matches=False)
    return k.set_index("index")["after"].reindex(keys.index).fillna(1.0)


def todays_shares(q: pd.DataFrame, splits: pd.DataFrame) -> pd.Series:
    """Each quarter's share count in TODAY's split basis (to go with the
    adjusted price).

    FMP's count (the 10-Q's weighted average) is in no single basis. It is
    restated for forward splits (NVDA 2023: 24.7B, after its 2024 10:1) and
    for many reverse splits (Lucid 2021: 164M, after its 2025 1:10), but
    not for others (Hyzon: 247M for years, before its 1:50), and sometimes
    for some of them only (Canoo GOEV 2023-09: for its 1:23, not its 1:20).

    For each quarter, the options: restated for none of the later splits,
    for the first one, the first two, ..., or as the PRIOR guesses - forward
    splits yes, reverse splits no. Over the company's whole history pick
    the options that keep the count SMOOTH from quarter to quarter - a
    split moves it much more than a quarter's issuance does (dynamic
    programming, like a shortest path). The evidence for a split is at the
    split: the last count before it vs the first one after. So the prior
    is charged there only, once per split (PRIOR_COST) - it decides when
    that evidence is missing or weak, e.g. a company that died before
    reporting after its split. The quarters further back follow smoothly -
    and changing basis costs SWITCH_COST, or a real jump (Lucid's SPAC
    merger in 2021: 30x the shares) could hide a change of basis.

    A count EXACTLY equal to the quarter before is a copy, in that quarter's
    basis: Hyzon's 246,788,000 after its 1:50 was its pre-split count.
    """
    out = q["q_shares"].astype(float)
    by_symbol = dict(tuple(splits.groupby("symbol")))
    for symbol, g in q[q["symbol"].isin(by_symbol)].groupby("symbol"):
        dates, ratios = by_symbol[symbol]["date"].to_numpy(), by_symbol[symbol]["ratio"].to_numpy()
        logs, costs, back = [], [], []        # per quarter, per option
        last = None                           # the previous quarter's options
        before = None
        q_dates = g["q_date"].to_numpy()
        next_dates = np.r_[q_dates[1:], np.datetime64("2100-01-01")]
        for q_date, next_date, shares in zip(q_dates, next_dates, g["q_shares"].to_numpy()):
            if shares == before:                      # a copy: same options as the quarter before
                at_split = (last_dates > q_date) & (last_dates <= next_date)
                back.append(np.arange(len(logs[-1])))
                logs.append(logs[-1])
                costs.append(costs[-1] + PRIOR_COST * ((last != (last_ratios > 1)) & at_split).sum(axis=1))
                continue
            before = shares
            r = ratios[dates > q_date]
            prior = r > 1
            # one row per option: is each later split already in the count?
            options = np.vstack([np.arange(len(r)) < k for k in range(len(r) + 1)] + [prior])
            x = np.log(shares) + (~options * np.log(r)).sum(axis=1)   # log count, today's basis
            at_split = dates[dates > q_date] <= next_date     # the splits before the next quarter
            cost = PRIOR_COST * ((options != prior) & at_split).sum(axis=1)
            if logs:
                common = last[:, last.shape[1] - len(r):]      # its view of the same splits
                switch = (options[:, None, :] != common[None, :, :]).sum(axis=2)
                path = costs[-1][None, :] + np.abs(x[:, None] - logs[-1][None, :]) + SWITCH_COST * switch
                back.append(path.argmin(axis=1))
                cost = cost + path.min(axis=1)
            logs.append(x)
            costs.append(cost)
            last, last_dates, last_ratios = options, dates[dates > q_date], r
        best = int(np.argmin(costs[-1]))
        for t in range(len(logs) - 1, -1, -1):     # walk the cheapest path back
            out[g.index[t]] = np.exp(logs[t][best])
            if t:
                best = back[t - 1][best]
    return out


def quarterly_caps(splits: pd.DataFrame) -> pd.DataFrame:
    """enterprise-values answers: one row per company per fiscal quarter end.
    FMP's market cap = adjusted price x its share count; put the count in
    today's basis too (todays_shares). FMP's own market cap is kept
    otherwise: it counts every share class (Blue Owl, IBKR), the 10-Q's
    weighted average only class A."""
    rows = []
    for path in EV_DIR.glob("*.json"):
        for r in json.loads(path.read_text())["data"] or []:
            rows.append((r["symbol"], r["date"], r.get("stockPrice"), r.get("numberOfShares"),
                         r.get("marketCapitalization")))
    q = pd.DataFrame(rows, columns=["symbol", "q_date", "q_price", "q_shares", "fmp_mcap"])
    q["q_date"] = pd.to_datetime(q["q_date"])
    for c in ("q_price", "q_shares", "fmp_mcap"):
        q[c] = pd.to_numeric(q[c], errors="coerce").astype(float)
    q = q[(q["q_price"] > 0) & (q["q_shares"] > 0) & (q["fmp_mcap"] > 0)].drop_duplicates(["symbol", "q_date"])
    q = q.sort_values(["symbol", "q_date"]).reset_index(drop=True)
    q["q_mcap"] = q["fmp_mcap"] * todays_shares(q, splits) / q["q_shares"]
    q = q[q["q_mcap"] < MAX_MARKET_CAP]
    changed = (q["q_mcap"] / q["fmp_mcap"] - 1).abs() > 0.01
    print(f"Quarters whose share count was in an older split basis (market cap re-based): "
          f"{changed.sum():,} of {len(q):,}, {q.loc[changed, 'symbol'].nunique():,} symbols")
    return q.drop(columns=["q_shares", "fmp_mcap"])


def market_cap(m: pd.DataFrame) -> pd.DataFrame:
    """Each month: the latest quarter-end market cap, moved with the price.

        mcap(month) = mcap(quarter end) x adj_close(month) / adj_close(quarter end)

    A split changes the share count and the price in opposite directions and
    leaves market cap alone, and adjusted prices are already split-adjusted -
    so the ratio is right across splits. (It drifts slightly by dividends,
    and misses new shares issued since the quarter.)

    Found in P11: enterprise-values' "stockPrice" is NOT the actual price
    but split-adjusted to today, and its share count often is not -
    Hyzon (HYZN), before its 1:50 reverse split, came out at $61B in Oct
    2021 with a "price" of $260.50 (really $5.21, $1.2B). quarterly_caps() now
    puts the share count in today's basis too, and the actual price is the
    adjusted one times the splits still to come (later_splits).

    Found 2026-10-26: adj_close(quarter end) used to be the MONTH-END price
    of the quarter's month. For a quarter that does not end on a month end
    (52/53-week years) the move in between stayed in the cap until the next
    quarter: Dell's quarter of 2026-05-01 ($210, $136B) was based on May's
    close after its +33% earnings day ($420), so June came out at $140B, not
    $280B. Now it is the close nearest the quarter date (prices_on).
    The first version's outputs are kept as *_v1.parquet.
    """
    banner("STEP 2 - MARKET CAP AND ACTUAL SHARE PRICE, EVERY MONTH")
    splits = split_history()
    q = quarterly_caps(splits)
    print(f"Quarterly market caps: {len(q):,} rows for {q['symbol'].nunique():,} companies")
    q["q_adj"] = quarter_date_prices(q)
    q = q[q["q_adj"].notna()].sort_values("q_date")

    # For every company-month, the latest quarter end on or before it.
    m = m.copy()
    m["month_end"] = m["month"].dt.to_timestamp(how="end").dt.normalize()
    m = pd.merge_asof(m.sort_values("month_end"), q[["symbol", "q_date", "q_price", "q_mcap", "q_adj"]],
                      left_on="month_end", right_on="q_date", by="symbol", direction="backward")
    age = (m["month_end"] - m["q_date"]).dt.days
    fresh = age <= STALE_QUARTERS * 92
    growth = m["adj_close"] / m["q_adj"]
    m["mcap"] = (m["q_mcap"] * growth).where(fresh)
    m["price"] = (m["q_price"] * growth * later_splits(m, splits, "month_end")).where(fresh)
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
