"""
download_earnings.py  (P10.1a - earnings announcements from FMP)
=================================================================
One request per symbol: every quarterly earnings announcement - the date,
the actual EPS and revenue, and the analysts' consensus estimate before it.

    caffeinate -i python -u download_earnings.py > output_download_earnings.log 2>&1

Symbols: every ticker the monthly panel (P6) uses from 2020-06 on - the
study (2021-2026) plus six months before, so the first months' signals
have an announcement behind them. ~6,000 requests at the shared 150 a
minute (fmp.py) is ~40 minutes; cached answers are free on a re-run.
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
LIMIT = 100            # announcements back: 25 years, the same as P6's quarterly statements


def main() -> None:
    p = pd.read_parquet(PANEL, columns=["ticker", "month"])
    symbols = sorted(p.loc[p["month"] >= pd.Period(FROM, "M"), "ticker"].dropna().unique())
    print(f"Symbols used by the panel from {FROM} on: {len(symbols):,}")
    answers = download.run("earnings announcements",
                           [("earnings", {"symbol": s, "limit": LIMIT}) for s in symbols])
    have = sum(1 for a in answers if a)
    print(f"\nSymbols with at least one announcement: {have:,} of {len(symbols):,}")
    print(f"DONE. {fmp.progress()}")


if __name__ == "__main__":
    main()
