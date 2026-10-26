"""
build_iv_signals.py  (P14.3a - IB's daily implied volatility -> monthly signals)
================================================================================
No API calls: reads download_iv.py's daily files and P7's price volatility.

    python build_iv_signals.py

    STEP 1  Month-end values from the daily files (cleaned as check_iv.py says)
    STEP 2  The signals, and how they relate to volatility we already had

Each signal is known at the month's last trading day (IB's daily bar is
the close) and is matched with NEXT month's return, as every factor since P8.
Clean: an IV more than 5 days old at the month's end does not count, and an
IV outside 5% .. 300% is junk (check_iv.py STEP 3: NAKA 1,965, TECH 1.3%).

The signals - directions fixed BEFORE testing, from the papers:
    iv          30-day implied volatility. Low = good (like low volatility, P7)
    iv_rv       IV minus IB's 30-day realised volatility (HV). Low = good:
                options pricing LESS risk than the stock just showed predicts
                higher returns (Bali & Hovakimian 2009)
    d_iv        change in IV over the month. Low = good: IV rising faster
                than the market's predicts lower returns (An, Ang, Bali &
                Cakici 2014; they use calls and puts separately, we have one IV)
    iv_excess   IV minus what the stock's own 12-month price volatility
                predicts (a cross-sectional fit each month). Low = good. Asks
                the question check_iv.py raised: anything BEYOND low volatility?
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
P7 = ROOT / "data" / "p7" / "panel_price_signals.parquet"
OUT = ROOT / "data" / "p14"
BARS = OUT / "ib"
SIGNALS_FILE = OUT / "iv_monthly.parquet"
STALE_DAYS = 5
IV_RANGE = (0.05, 3.0)
SIGNALS = ["iv", "iv_rv", "d_iv", "iv_excess"]

# What to notice, written AFTER running.
MONTH_NOTES = (
    "  -> 2,708 daily IV prints fall outside 5% .. 300% and are dropped.\n"
    "  -> 62,673 company-months from 927 companies - ALL their months, also\n"
    "     those below $10B; iv_signal.py keeps the $10B+ ones."
)
SIGNAL_NOTES = (
    "  -> IV level IS volatility: rank correlation +0.90 with P7's 12-month\n"
    "     price volatility.\n"
    "  -> The other three are not (|corr| 0.03 or less) but go together\n"
    "     (+0.46 .. +0.54): when IV jumps this month (d_iv), it is also above\n"
    "     the stock's recent moves (iv_rv) and above its usual level\n"
    "     (iv_excess). Three views of one thing - options pricing more risk\n"
    "     than usual right now - and the thing the papers say predicts."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def month_ends() -> pd.DataFrame:
    banner("STEP 1 - MONTH-END VALUES FROM THE DAILY FILES")
    ends = pd.read_parquet(PANEL, columns=["month", "month_end"]).drop_duplicates("month")
    ends = ends.set_index("month").month_end
    rows, junk = [], 0
    for f in BARS.glob("*.parquet"):
        b = pd.read_parquet(f)
        if "iv" not in b:                                  # 'no iv' companies
            continue
        bad = b.iv.notna() & ~b.iv.between(*IV_RANGE)
        junk += bad.sum()
        b.loc[bad, "iv"] = np.nan
        b = b.dropna(subset=["iv"])
        b["month"] = b.date.dt.to_period("M")
        last = b.groupby("month").last()                   # the month's last day with an IV
        last = last[last.index.isin(ends.index)]
        age = (ends.reindex(last.index) - last.date).dt.days
        m = last.loc[age <= STALE_DAYS, ["iv", "hv"]]
        rows.append(m.reset_index().assign(symbol=f.stem))
    m = pd.concat(rows, ignore_index=True)
    print(f"Daily IV prints outside {IV_RANGE[0]:.0%} .. {IV_RANGE[1]:.0%}, dropped: {junk:,}")
    print(f"Company-months with a fresh month-end IV: {len(m):,} ({m.symbol.nunique():,} companies, "
          f"{m.month.min()} .. {m.month.max()})")
    if MONTH_NOTES:
        print(f"\nWhat to notice:\n{MONTH_NOTES}")
    return m


def signals(m: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 2 - THE SIGNALS, AND HOW THEY RELATE TO VOLATILITY WE ALREADY HAD")
    m = m.sort_values(["symbol", "month"]).copy()
    m["iv_rv"] = m.iv - m.hv
    prev = m.groupby("symbol").shift(1)
    m["d_iv"] = (m.iv - prev.iv).where(prev.month == m.month - 1)     # only from the month just before
    vol = pd.read_parquet(P7, columns=["symbol", "month", "volatility_12m"])
    m = m.merge(vol, on=["symbol", "month"], how="left")

    def excess(g: pd.DataFrame) -> pd.Series:
        ok = g.volatility_12m.gt(0) & g.iv.gt(0)
        if ok.sum() < 30:
            return pd.Series(np.nan, index=g.index)
        x, y = np.log(g.volatility_12m[ok]), np.log(g.iv[ok])
        b = np.polyfit(x, y, 1)
        return (np.log(g.iv) - np.polyval(b, np.log(g.volatility_12m))).where(ok)

    m["iv_excess"] = m.groupby("month", group_keys=False)[["iv", "volatility_12m"]].apply(excess)
    print("Coverage (company-months with the signal):")
    print("  " + "  ".join(f"{s} {m[s].notna().sum():,}" for s in SIGNALS))
    print("\nSpread of each signal (median and the middle 90%):")
    for s in SIGNALS:
        q = m[s].quantile([0.05, 0.5, 0.95])
        print(f"  {s:10s} {q[0.5]:+.3f}  [{q[0.05]:+.3f} .. {q[0.95]:+.3f}]")
    rank = m.groupby("month")[SIGNALS + ["volatility_12m"]].rank(pct=True)
    corr = rank.groupby(m.month).corr(method="spearman").groupby(level=1).mean()
    order = SIGNALS + ["volatility_12m"]
    print("\nRank correlation within the month, averaged over months:\n")
    print(corr.loc[order, order].to_string(float_format="{:+.2f}".format))
    if SIGNAL_NOTES:
        print(f"\nWhat to notice:\n{SIGNAL_NOTES}")
    return m


def main() -> None:
    m = signals(month_ends())
    m[["symbol", "month"] + SIGNALS + ["hv"]].to_parquet(SIGNALS_FILE, index=False)
    print(f"\nSaved {SIGNALS_FILE.relative_to(ROOT)}")
    print("\nDONE.")


if __name__ == "__main__":
    main()
