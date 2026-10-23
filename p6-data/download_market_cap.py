"""
download_market_cap.py  (P6.3a - the one small extra download)
==============================================================
The prices from download.py are ADJUSTED (dividends and splits folded in):
right for returns, wrong for market cap. FMP's enterprise-values endpoint
gives, per fiscal quarter, the actual share price, share count and market
cap - about 4 KB per company compressed.

    caffeinate -i python -u download_market_cap.py > output_market_cap.log 2>&1

    STAGE 1  Quarterly market cap (enterprise-values)
    STAGE 2  Split history - added after P11 found inflated market caps:
             enterprise-values' "actual" price is in fact split-adjusted,
             its share count often is not (see prices.market_cap)
"""

from __future__ import annotations

import download
import pandas as pd
import universe

QUARTERS = 100   # 25 years back


def main() -> None:
    symbols = pd.read_parquet(universe.OUT / "universe.parquet")["symbol"].tolist()
    jobs = [("enterprise-values", {"symbol": s, "period": "quarter", "limit": QUARTERS})
            for s in symbols]
    download.run("Quarterly market cap (enterprise-values)", jobs)
    jobs = [("splits", {"symbol": s}) for s in symbols]
    download.run("Split history (splits)", jobs)
    print(f"\nDONE. {download.fmp.progress()}")


if __name__ == "__main__":
    main()
