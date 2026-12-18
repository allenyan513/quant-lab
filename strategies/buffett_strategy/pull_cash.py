"""Pull Berkshire Hathaway's cash and Treasury bills, quarter by quarter, into your own data (data/mine/).

    uv run python strategies/buffett_strategy/pull_cash.py --user-agent "Your Name you@example.com"

Berkshire's "cash" is mostly US Treasury bills, and where they sit in its balance sheet changed: until 2016 Q3 they
were counted in cash and cash equivalents; from 2016 Q4 Berkshire shows them on their own line ("short-term investments
in U.S. Treasury Bills"). Neither source has a clean series on its own:
    - the SEC's XBRL facts (data.sec.gov) have the consolidated cash until 2017, but no T-bill line (Berkshire tags it
      with its own name, which the SEC feed leaves out);
    - FMP's balance sheet (your FMP key) has cash + short-term investments that match Berkshire's published figures from
      2016 Q4, but before that its "short-term investments" mixes in other securities and its total does not add up.
So the series takes the SEC's cash up to 2016 Q3 (FMP's cash where the SEC has no figure) and FMP's cash + short-term
investments from 2016 Q4. The SEC download is kept in data/mine/sec13f/companyfacts.json.

Writes one of your own tables (quantlab/data/mine.py; read it with portal.mine("berkshire_cash")):
    berkshire_cash   date (quarter end), known_date (the day the 10-Q or 10-K was filed), cash_usd (cash and cash
                     equivalents), tbills_usd (from 2016 Q4; empty before, when T-bills were inside cash),
                     total_usd (cash + T-bills), source
"""

from __future__ import annotations

import argparse
import json
import sys

import httpx
import pandas as pd
from quantlab.core.settings import load
from quantlab.data import mine
from quantlab.data.providers.fmp.client import FmpClient

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK0001067983.json"
SPLIT = pd.Timestamp("2016-12-31")          # the first quarter end with T-bills on their own line
FIRST = pd.Timestamp("2007-03-31")


def sec_cash(facts: dict) -> pd.DataFrame:
    """Consolidated cash and cash equivalents at each quarter end, as first filed (later restatements are ignored)."""
    rows = [x for x in facts["facts"]["us-gaap"]["CashAndCashEquivalentsAtCarryingValue"]["units"]["USD"]
            if x.get("form") in ("10-Q", "10-K")]
    t = pd.DataFrame(rows, columns=["end", "val", "filed"])
    t = t.assign(date=pd.to_datetime(t["end"]), known_date=pd.to_datetime(t["filed"]))
    t = t[t["date"].dt.is_quarter_end].sort_values("known_date").drop_duplicates("date")
    return t.set_index("date")[["val", "known_date"]].rename(columns={"val": "cash_usd"})


def combine(facts: dict, fmp_rows: list[dict]) -> pd.DataFrame:
    """One row per quarter end from FIRST: the SEC's cash before SPLIT, FMP's cash + short-term investments from it."""
    f = pd.DataFrame(fmp_rows)
    f = pd.DataFrame({"date": pd.to_datetime(f["date"]), "known_date": pd.to_datetime(f["filingDate"]),
                      "cash_usd": f["cashAndCashEquivalents"].astype(float),
                      "tbills_usd": f["shortTermInvestments"].astype(float)}).set_index("date").sort_index()
    sec = sec_cash(facts)
    rows = []
    for day, r in f[f.index >= FIRST].iterrows():
        if day >= SPLIT:
            rows.append({"date": day, "known_date": r["known_date"], "cash_usd": r["cash_usd"],
                         "tbills_usd": r["tbills_usd"], "source": "FMP cash + short-term investments"})
        elif day in sec.index:
            # SEC's XBRL starts in 2009: earlier quarters appear there only as comparisons in later filings, so the
            # original filing date comes from FMP when it is earlier
            known = min(sec.at[day, "known_date"], r["known_date"])
            rows.append({"date": day, "known_date": known, "cash_usd": sec.at[day, "cash_usd"],
                         "tbills_usd": float("nan"), "source": "SEC cash and cash equivalents"})
        else:
            rows.append({"date": day, "known_date": r["known_date"], "cash_usd": r["cash_usd"],
                         "tbills_usd": float("nan"), "source": "FMP cash and cash equivalents"})
    out = pd.DataFrame(rows)
    out["total_usd"] = out["cash_usd"] + out["tbills_usd"].fillna(0)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--user-agent", required=True, help='who is asking, for the SEC: "Your Name you@example.com"')
    args = ap.parse_args(argv)
    settings = load()
    cache = mine.folder(settings.data_root) / "sec13f"
    cache.mkdir(parents=True, exist_ok=True)
    with httpx.Client(headers={"User-Agent": args.user_agent}, timeout=60, follow_redirects=True) as http:
        r = http.get(FACTS_URL)
        r.raise_for_status()
    (cache / "companyfacts.json").write_text(r.text)
    with FmpClient(settings.fmp_api_key, rate=settings.fmp_rate) as fmp:
        fmp_rows = fmp.get("balance-sheet-statement", symbol="BRK-B", period="quarter", limit=120)
    table = combine(json.loads(r.text), fmp_rows)
    mine.save("berkshire_cash", table, settings.data_root)
    print(f"berkshire_cash: {len(table)} quarters, {table['date'].min():%Y-%m-%d} to {table['date'].max():%Y-%m-%d}")
    print(table["source"].value_counts().to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
