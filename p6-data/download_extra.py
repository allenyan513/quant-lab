"""
download_extra.py  (P6.3a - fill in the companies the corrected filters added)
==============================================================================
universe.py's first filters dropped dead companies with incomplete profiles
(no country, no CIK). The corrected universe adds them back. The study now
covers 2021-2026 only (Allen's choice: the years where FMP has the dead
companies), so a newcomer is worth downloading only if it still traded at
the end of 2020 or later.

    caffeinate -i python -u download_extra.py > output_download_extra.log 2>&1

    STAGE 1  Recent prices (2015 onward) for every listing - cached for most
    STAGE 2  Statements and quarterly market cap for those trading from
             ACTIVE_FROM on - again cached for most

Run it AFTER download_market_cap.py: two downloads at once would together
exceed the share of the rate limit that is ours.
"""

from __future__ import annotations

import download
import pandas as pd
import universe

ACTIVE_FROM = "2020-12-01"   # traded on or after this day -> inside the study


def main() -> None:
    symbols = pd.read_parquet(universe.OUT / "universe.parquet")["symbol"].tolist()
    print(f"Universe: {len(symbols):,} listings")

    start, end = download.PRICE_PIECES[1]          # the same piece as download.py
    jobs = [("historical-price-eod/dividend-adjusted", {"symbol": s, "from": start, "to": end})
            for s in symbols]
    answers = download.run("STAGE 1 - recent prices", jobs)
    recent = [s for s, a in zip(symbols, answers)
              if a and max(r["date"] for r in a) >= ACTIVE_FROM]
    print(f"\nTrading on or after {ACTIVE_FROM}: {len(recent):,} of {len(symbols):,}")

    jobs = ([(st, {"symbol": s, "period": p, "limit": lim})
             for s in recent for st in download.STATEMENTS
             for p, lim in (("annual", download.ANNUAL_LIMIT), ("quarter", download.QUARTER_LIMIT))]
            + [("enterprise-values", {"symbol": s, "period": "quarter", "limit": 100}) for s in recent])
    download.run("STAGE 2 - statements and quarterly market cap", jobs)
    print(f"\nDONE. {download.fmp.progress()}")


if __name__ == "__main__":
    main()
