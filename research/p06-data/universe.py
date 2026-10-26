"""
universe.py  (P6.1 - which companies are in the study?)
=======================================================
Phase 1's data held only companies that still existed when it was built
(P5, STEP 5). Phase 2 starts from a list that includes the DEAD ones too.

    python universe.py

    STEP 1  Candidates: every symbol with financial statements in USD
    STEP 2  Profiles: what each candidate is (Neon dev DB first, then FMP)
    STEP 3  Filters: keep US common stocks, one row per company (CIK)
    STEP 4  Checks: are the companies we know died actually in the list?

Output: data/p6/universe.parquet (gitignored), one row per listing.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fmp
import pandas as pd
import psycopg2

OUT = fmp.ROOT / "data" / "p6"

# Suffixes that mark securities which are not common shares: preferred
# shares (JPM-PJ), units (APCA-UN), warrants (-WT), rights (-RI).
NOT_COMMON = re.compile(r"-(P[A-Z]?|UN|U|WT|WS|W|RI|R)$")
# The same, by NAME - some carry no suffix (QSIAW is a warrant, LILKV a
# "when issued" line, AMBKP a trust preferred).
NOT_COMMON_NAME = re.compile(r"warrant|when issued|\bpfd\b|preferred|depositary|\bunits?\b|"
                             r"\brights?\b|\bnotes?\b|debenture", re.IGNORECASE)
MAJOR_EXCHANGES = {"NYSE", "NASDAQ", "AMEX"}

# Companies we KNOW were delisted, and how (STEP 4).
KNOWN_DEAD = {
    "TWTR": "taken private 2022", "ATVI": "acquired 2023", "SIVB": "bank failure 2023",
    "FRC": "bank failure 2023", "BBBY": "bankruptcy 2023", "CELG": "acquired 2019",
    "YHOO": "sold 2017", "MON": "acquired 2018", "LEH": "bankruptcy 2008",
}


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ===========================================================================
# STEP 1 - CANDIDATES
# ===========================================================================
def candidates() -> pd.DataFrame:
    banner("STEP 1 - CANDIDATES: EVERY SYMBOL WITH FINANCIAL STATEMENTS IN USD")
    rows = pd.DataFrame(fmp.get("financial-statement-symbol-list"))
    print(f"Symbols with financial statements at FMP: {len(rows):,}")
    usd = rows[(rows["tradingCurrency"] == "USD") & (rows["reportingCurrency"] == "USD")]
    print(f"  traded AND reported in USD:              {len(usd):,}")
    common = usd[~usd["symbol"].str.contains(NOT_COMMON)]
    print(f"  minus preferred / units / warrants / rights (by symbol suffix): "
          f"{len(common):,}")
    print("\n  The statement list includes companies that no longer trade - unlike\n"
          "  FMP's delisted-companies list, which our plan limits to the latest 100.")
    return common[["symbol", "companyName"]].reset_index(drop=True)


# ===========================================================================
# STEP 2 - PROFILES
# ===========================================================================
def neon_profiles(symbols: list[str]) -> dict[str, dict]:
    """Profiles already stored in the Neon dev DB (FMP's format, 2026 snapshot)."""
    with psycopg2.connect(fmp.read_env("NEON_URL")) as conn, conn.cursor() as cur:
        cur.execute("select symbol, data from data_company_profile where symbol = any(%s)",
                    (symbols,))
        return {symbol: data for symbol, data in cur.fetchall()}


def fmp_profile(symbol: str) -> dict | None:
    data = fmp.get("profile", symbol=symbol)
    return data[0] if isinstance(data, list) and data else None


def profiles(cands: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 2 - PROFILES: WHAT IS EACH CANDIDATE?")
    symbols = cands["symbol"].tolist()
    found = neon_profiles(symbols)
    from_neon = set(found)
    print(f"From the Neon dev DB:  {len(found):,} profiles (saves that many requests)")
    missing = [s for s in symbols if s not in found]
    print(f"Still needed from FMP: {len(missing):,} "
          f"(~{len(missing) / fmp.REQUESTS_PER_MINUTE:.0f} min at "
          f"{fmp.REQUESTS_PER_MINUTE}/min; cached, so a re-run is free)")

    done = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        for symbol, prof in zip(missing, pool.map(fmp_profile, missing)):
            done += 1
            if prof:
                found[symbol] = prof
            if done % 1000 == 0:
                print(f"    ... {done:,} / {len(missing):,}  {fmp.progress()}", flush=True)
    print(f"Profiles in hand: {len(found):,} of {len(symbols):,}  "
          f"(FMP {fmp.stats['requests']:,} requests, {fmp.stats['cache hits']:,} from cache)")

    keep = ["symbol", "companyName", "cik", "exchange", "country", "sector", "industry",
            "isEtf", "isFund", "isAdr", "isActivelyTrading", "ipoDate", "marketCap"]
    table = pd.DataFrame([{k: p.get(k) for k in keep} | {"symbol": s} for s, p in found.items()])
    table["source"] = ["neon" if s in from_neon else "fmp" for s in table["symbol"]]
    return table


# ===========================================================================
# STEP 3 - FILTERS
# ===========================================================================
def filters(prof: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - FILTERS: US COMMON STOCKS, ONE ROW PER LISTING")
    print("Exchange x still trading, before any filter:\n")
    print(pd.crosstab(prof["exchange"].fillna("-"), prof["isActivelyTrading"].fillna("-"),
                      margins=True).sort_values("All", ascending=False).head(12).to_string())

    steps = [
        ("not an ETF or fund", lambda d: ~d["isEtf"].fillna(False) & ~d["isFund"].fillna(False)),
        ("not an ADR", lambda d: ~d["isAdr"].fillna(False)),
        # Old, dead companies often have INCOMPLETE profiles - no country
        # (Reynolds American, Time Warner, Whole Foods), no CIK. Requiring
        # them would quietly drop the dead again (survivorship bias). So a
        # company that no longer trades may have a blank country, and a
        # missing CIK is filled from its financial statements later.
        ("country = US (blank allowed if no longer trading)",
         lambda d: (d["country"] == "US") | (d["country"].isna() & ~d["isActivelyTrading"].fillna(False))),
        ("not a warrant / preferred / unit by name",
         lambda d: ~d["companyName"].fillna("").str.contains(NOT_COMMON_NAME)),
        ("not a shell company / SPAC", lambda d: d["industry"] != "Shell Companies"),
        # A delisted company often shows "OTC" today although it traded on
        # NASDAQ while alive, so dead companies stay whatever their exchange.
        # Only companies that trade NOW and only over the counter are dropped.
        ("major exchange, or no longer trading",
         lambda d: d["exchange"].isin(MAJOR_EXCHANGES) | ~d["isActivelyTrading"].fillna(False)),
    ]
    d = prof.copy()
    print(f"\n  profiles                         {len(d):>6,}")
    for name, rule in steps:
        d = d[rule(d)]
        print(f"  {name:<32} {len(d):>6,}")
    print("\n  What is left, by where it trades NOW and whether it still trades\n"
          "  (minimum price and size are applied month by month in 6.3):\n")
    print(pd.crosstab(d["exchange"].fillna("-"), d["isActivelyTrading"].fillna("-"),
                      margins=True).sort_values("All", ascending=False).head(8).to_string())

    # One company (CIK) with several share classes (GOOGL / GOOG, BRK-A / BRK-B).
    multi = d.groupby("cik")["symbol"].transform("count") > 1
    print(f"\n  CIKs with more than one listed symbol: {d.loc[multi, 'cik'].nunique():,} "
          f"companies, {multi.sum():,} symbols. e.g.:")
    for cik, g in list(d[multi].groupby("cik"))[:6]:
        print(f"    CIK {cik}: {', '.join(g['symbol'])}")
    return d


# ===========================================================================
# STEP 4 - CHECKS
# ===========================================================================
def checks(universe: pd.DataFrame, prof: pd.DataFrame) -> None:
    banner("STEP 4 - CHECKS: ARE THE COMPANIES WE KNOW DIED IN THE LIST?")
    for symbol, what in KNOWN_DEAD.items():
        if symbol in set(universe["symbol"]):
            where = "IN the universe"
        elif symbol in set(prof["symbol"]):
            where = "has a profile, filtered out"
        else:
            where = "NOT at FMP"
        print(f"  {symbol:<5} ({what:<20}) {where}")
    active = universe["isActivelyTrading"].fillna(False)
    print(f"\n  Universe: {len(universe):,} listings - {active.sum():,} still trading, "
          f"{(~active).sum():,} no longer trading ({(~active).mean():.0%}).")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    cands = candidates()
    prof = profiles(cands)
    prof.to_parquet(OUT / "profiles.parquet")
    universe = filters(prof)
    checks(universe, prof)
    universe.to_parquet(OUT / "universe.parquet")
    print(f"\nSaved -> {OUT / 'universe.parquet'}\nFMP: {fmp.progress()}")


if __name__ == "__main__":
    main()
