"""Pull Berkshire Hathaway's 13F holdings from the SEC into your own data (data/mine/).

    uv run python strategies/buffett_strategy/pull_13f.py --user-agent "Your Name you@example.com"

The SEC asks every script to say who it is (a name and an email in the User-Agent) and refuses requests without one;
it is sent only to sec.gov. Filings are kept in data/mine/sec13f/ so a rerun downloads only new ones. CUSIPs are turned
into the ticker the local data uses today (its symbols table keeps each company's latest ticker only): first by
cusip_symbols.csv, checked by hand (companies renamed, given a new CUSIP, or that FMP's search answers wrongly; a blank
there = a company not in the local data, left without a ticker rather than matched to whoever uses its old ticker now),
then by FMP's CUSIP search (your FMP key), kept in data/mine/sec13f/cusips.json.

Writes two of your own tables (quantlab/data/mine.py; read them with portal.mine(name)):
    berkshire_13f_filings  every row of every filing: date (quarter end), known_date (filed), cusip, shares, value_usd,
                           form, amendment, accession
    berkshire_13f          each quarter's holdings once all its filings are out (sec13f.quarters), plus symbol
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

import httpx
import pandas as pd
import sec13f
from quantlab.core.settings import load
from quantlab.data import mine
from quantlab.data.providers.fmp.client import FmpClient, FmpError

CIK = "0001067983"                       # Berkshire Hathaway Inc.
SUBMISSIONS = "https://data.sec.gov/submissions/"
ARCHIVES = f"https://www.sec.gov/Archives/edgar/data/{int(CIK)}/"
BY_HAND = Path(__file__).with_name("cusip_symbols.csv")
GAP = 0.15                               # seconds between SEC requests (the SEC allows 10 a second)


def filings(http: httpx.Client, first_period: date) -> list[dict]:
    """Berkshire's 13F-HR and 13F-HR/A filings for quarters from first_period on, oldest first."""
    index = http.get(f"{SUBMISSIONS}CIK{CIK}.json").raise_for_status().json()
    pages = [index["filings"]["recent"]]
    for extra in index["filings"].get("files", []):
        time.sleep(GAP)
        pages.append(http.get(SUBMISSIONS + extra["name"]).raise_for_status().json())
    out = []
    for p in pages:
        for form, acc, filed, period in zip(p["form"], p["accessionNumber"], p["filingDate"], p["reportDate"], strict=True):
            if form in sec13f.FORMS and period and date.fromisoformat(period) >= first_period:
                out.append({"form": form, "accession": acc, "filed": filed, "period": period})
    return sorted(out, key=lambda f: (f["filed"], f["accession"]))


def download(http: httpx.Client, accession: str, cache: Path) -> str:
    path = cache / f"{accession}.txt"
    if not path.exists():
        time.sleep(GAP)
        r = http.get(f"{ARCHIVES}{accession.replace('-', '')}/{accession}.txt").raise_for_status()
        path.write_text(r.text)
    return path.read_text()


def pick_symbol(found: list[dict]) -> str | None:
    """FMP's answers for one CUSIP → the US ticker: one without an exchange suffix (AAPL, not AAPL.MX)."""
    symbols = [f.get("symbol") for f in found if f.get("symbol")]
    us = [s for s in symbols if "." not in s]
    return us[0] if us else (symbols[0].split(".")[0] if symbols else None)


def symbols(cusips: list[str], cache: Path, fmp: FmpClient) -> dict[str, str | None]:
    path = cache / "cusips.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    by_hand = pd.read_csv(BY_HAND, dtype=str, keep_default_na=False).set_index("cusip")["symbol"].to_dict()
    for c in cusips:
        if c not in known and c not in by_hand:
            try:
                known[c] = pick_symbol(fmp.get("search-cusip", cusip=c))
            except FmpError as e:
                print(f"  FMP has no answer for {c}: {e}")
                known[c] = None
    path.write_text(json.dumps(known, indent=1, sort_keys=True))
    # a blank in the hand list means "not in the local data": no ticker, rather than one that now names another company
    return {c: (by_hand[c] or None) if c in by_hand else known.get(c) for c in cusips}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--user-agent", required=True, help='who is asking, for the SEC: "Your Name you@example.com"')
    ap.add_argument("--first-period", default="2007-12-31",
                    help="the first quarter end to pull (default 2007-12-31: the quarter before 2008, to see 2008's buys)")
    args = ap.parse_args(argv)
    settings = load()
    cache = mine.folder(settings.data_root) / "sec13f"
    cache.mkdir(parents=True, exist_ok=True)

    with httpx.Client(headers={"User-Agent": args.user_agent}, timeout=60, follow_redirects=True) as http:
        todo = filings(http, date.fromisoformat(args.first_period))
        print(f"{len(todo)} filings from {todo[0]['period']} to {todo[-1]['period']}")
        parts, failed = [], []
        for f in todo:
            try:
                parsed = sec13f.parse(download(http, f["accession"], cache))
            except (sec13f.ParseError, httpx.HTTPError, ValueError) as e:
                failed.append((f["accession"], str(e)))
                continue
            parts.append(sec13f.rows(parsed, f["accession"]))
    for acc, why in failed:
        print(f"  could not read {acc}: {why}")
    if not parts:
        return 1
    rows = pd.concat(parts, ignore_index=True)
    held = sec13f.quarters(rows)
    with FmpClient(settings.fmp_api_key, rate=settings.fmp_rate) as fmp:
        tickers = symbols(sorted(held["cusip"].unique()), cache, fmp)
    held["symbol"] = held["cusip"].map(tickers)

    mine.save("berkshire_13f_filings", rows, settings.data_root)
    mine.save("berkshire_13f", held, settings.data_root)
    missing = held[held["symbol"].isna()].drop_duplicates("cusip")
    print(f"berkshire_13f_filings: {len(rows):,} rows from {len(parts)} filings")
    print(f"berkshire_13f: {len(held):,} holdings in {held['date'].nunique()} quarters, "
          f"{held['cusip'].nunique()} CUSIPs, {len(missing)} without a ticker")
    for _, m in missing.iterrows():
        print(f"  no ticker: {m['cusip']} {m['issuer']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
