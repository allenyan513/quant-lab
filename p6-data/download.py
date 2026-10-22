"""
download.py  (P6.2 - the overnight download)
============================================
One unattended run that fetches everything P6 needs from FMP, the most
valuable data first, so that if it stops early the core is already in hand.

    caffeinate -i python -u download.py > output_download.log 2>&1

    STAGE 1  Profiles and the universe (universe.py; cached, so mostly free)
    STAGE 2  Annual statements: income, balance sheet, cash flow
    STAGE 3  Daily dividend-adjusted prices, 2003 to today, in two pieces
    STAGE 4  Quarterly statements (the extra: fresher fundamentals)

Every answer is cached (fmp.py), so the run can stop and restart at any
point. It stops by itself when the project's bandwidth passes fmp's budget
(10 GB, counted UNcompressed - the safe side until we know how FMP bills).
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import fmp
import pandas as pd
import universe

STATEMENTS = ["income-statement", "balance-sheet-statement", "cash-flow-statement"]
ANNUAL_LIMIT = 25      # fiscal years back - enough for 2003 onward
QUARTER_LIMIT = 100    # quarters back - 25 years
# Prices from 2003 (a year before the study starts in 2004, for momentum).
# One answer holds at most 5,000 days, so two pieces of ~12 years each.
PRICE_PIECES = [("2003-01-01", "2014-12-31"), ("2015-01-01", "2026-10-21")]
WORKERS = 8
REPORT_EVERY = 1_000


def run(name: str, jobs: list[tuple[str, dict]]) -> list:
    """Run (endpoint, params) jobs in parallel, printing progress and an ETA."""
    print(f"\n--- {name}: {len(jobs):,} requests (cached ones are free) ---", flush=True)
    start, results = time.monotonic(), []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for i, result in enumerate(pool.map(lambda job: fmp.get(job[0], **job[1]), jobs), 1):
            results.append(result)
            if i % REPORT_EVERY == 0 or i == len(jobs):
                rate = i / (time.monotonic() - start) * 60
                eta = (len(jobs) - i) / rate if rate else 0
                print(f"    {i:>7,} / {len(jobs):,}  ~{eta:4.0f} min left | {fmp.progress()}",
                      flush=True)
    return results


def last_year(answers: dict[str, list | None]) -> int:
    """Latest fiscal year in a company's annual statements (0 if none)."""
    years = [int(r["fiscalYear"]) for rows in answers.values() for r in (rows or [])
             if str(r.get("fiscalYear", "")).isdigit()]
    return max(years, default=0)


def main() -> None:
    print(f"Rate {fmp.REQUESTS_PER_MINUTE}/min, budget {fmp.BUDGET_BYTES / 1024 ** 3:.0f} GB "
          f"({fmp.METER}). Start: {fmp.progress()}")

    # STAGE 1 - profiles and the universe.
    universe.main()
    symbols = pd.read_parquet(universe.OUT / "universe.parquet")["symbol"].tolist()
    print(f"\nUniverse: {len(symbols):,} listings")

    # STAGE 2 - annual statements.
    annual = {s: {} for s in symbols}
    jobs = [(st, {"symbol": s, "period": "annual", "limit": ANNUAL_LIMIT})
            for s in symbols for st in STATEMENTS]
    for (st, params), answer in zip(jobs, run("STAGE 2 - annual statements", jobs)):
        annual[params["symbol"]][st] = answer

    # STAGE 3 - prices, only for companies with statements reaching 2003 or
    # later (a company that died before 2003 is outside the study).
    has_data = [s for s in symbols if last_year(annual[s]) >= 2003]
    print(f"\nWith annual statements reaching 2003 or later: {len(has_data):,} of {len(symbols):,}")
    jobs = [("historical-price-eod/dividend-adjusted", {"symbol": s, "from": a, "to": b})
            for s in has_data for a, b in PRICE_PIECES]
    run("STAGE 3 - daily adjusted prices", jobs)

    # STAGE 4 - quarterly statements.
    jobs = [(st, {"symbol": s, "period": "quarter", "limit": QUARTER_LIMIT})
            for s in has_data for st in STATEMENTS]
    run("STAGE 4 - quarterly statements", jobs)

    print(f"\nDONE. {fmp.progress()}")


if __name__ == "__main__":
    main()
