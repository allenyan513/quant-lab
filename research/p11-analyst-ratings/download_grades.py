"""
download_grades.py  (P11.1a - analysts' rating changes from FMP)
=================================================================
Two requests per symbol:
    grades              every rating change: date, broker, previous and new
                        rating, action (upgrade / downgrade / maintain ...)
    grades-historical   each month, how many analysts rate the stock strong
                        buy / buy / hold / sell / strong sell

    caffeinate -i python -u download_grades.py > output_download_grades.log 2>&1

Symbols: the same as P10 - every ticker the monthly panel uses from 2020-06
on. ~12,000 requests at the shared 150 a minute is ~80 minutes; cached
answers are free on a re-run.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "p06-data"))
import download  # noqa: E402  (P6's parallel runner, progress and ETA)
import fmp  # noqa: E402

PANEL = HERE.parent.parent / "data" / "p6" / "monthly_panel.parquet"
FROM = "2020-06"


def main() -> None:
    p = pd.read_parquet(PANEL, columns=["ticker", "month"])
    symbols = sorted(p.loc[p["month"] >= pd.Period(FROM, "M"), "ticker"].dropna().unique())
    print(f"Symbols used by the panel from {FROM} on: {len(symbols):,}")
    changes = download.run("rating changes", [("grades", {"symbol": s}) for s in symbols])
    print(f"\nSymbols with at least one rating change: {sum(1 for a in changes if a):,} of {len(symbols):,}")
    counts = download.run("monthly rating counts", [("grades-historical", {"symbol": s}) for s in symbols])
    print(f"\nSymbols with monthly rating counts: {sum(1 for a in counts if a):,} of {len(symbols):,}")
    print(f"DONE. {fmp.progress()}")


if __name__ == "__main__":
    main()
