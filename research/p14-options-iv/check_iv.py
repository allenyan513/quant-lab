"""
check_iv.py  (P14.1b - can IB's implied volatility be trusted?)
================================================================
No API calls: reads what download_iv.py saved, and P6's panel.

    python check_iv.py

    STEP 1  What IB returned, and is it the right company?
    STEP 2  Coverage: share of $10B+ company-months with an IV at month-end
    STEP 3  Values: ranges, stale prints, junk
    STEP 4  IV vs volatility from prices (IB's own HV and P7's 12-month)
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
P7 = ROOT / "data" / "p7" / "panel_price_signals.parquet"
OUT = ROOT / "data" / "p14"
BARS = OUT / "ib"
STATUS = OUT / "ib_status.parquet"
LARGE = 1e10
STALE_DAYS = 5            # an IV older than this at month-end does not count
WORDS = re.compile(r"[a-z0-9]+")
SKIP = {"inc", "corp", "corporation", "co", "company", "ltd", "plc", "the", "holdings", "group", "class",
        "common", "stock", "sa", "nv", "ag", "se", "de", "of", "and", "cl", "a", "b", "c", "lp", "trust"}

# What to notice, written AFTER running.
RETURNED_NOTES = (
    "  -> 932 of 1,032 have an IB contract. The 100 without: the 94 that left,\n"
    "     plus 6 still priced in 2026-09 (WBD, QRVO, PSKY, GWH, APGE, ATAI) that\n"
    "     IB now lists only on 'VALUE' (where it parks stocks no longer\n"
    "     trading) or not at all - most likely gone in October, after the panel.\n"
    "  -> 5 have prices but no IV from IB: BRK-A, NVR, CABO, BIPI, RNAZ.\n"
    "  -> The 6 name mismatches are the same companies under another name\n"
    "     (GE / GENERAL ELECTRIC, WAB / WABTEC, IAC / PEOPLE INC): no wrong match."
)
COVERAGE_NOTES = (
    "  -> 95% of $10B+ company-months have a fresh month-end IV. Almost all\n"
    "     the misses (1,988 of 2,146) are companies IB does not have at all -\n"
    "     the leavers, i.e. the survivorship gap calibrate_survivors.py sized.\n"
    "     That is why coverage climbs 91% (2021) -> 98% (2026)."
)
VALUES_NOTES = (
    "  -> Normal range: median IV 29%, 98% of months between 15% and 94%;\n"
    "     no stale (repeated) series at all among $10B+ names.\n"
    "  -> Junk: NAKA 2025 (IV 990 and 1,965 = 99,000%+) and TECH 2026-07 (1.3%\n"
    "     while the stock moved 54%). Real: GME 2021-01 (543%, the squeeze),\n"
    "     FHN 2022-12 (4.8%: pinned to TD's cash offer). Cap IV at 5%-300%.\n"
    "  -> The highest-IV list exposes FAKE large caps in P6: DGLY $170B, NAKA\n"
    "     $305B, CTXR, GPUS - market cap still wrong for some reverse-splitters\n"
    "     and shells. They all land in the HIGHEST-IV fifth, so they matter\n"
    "     there: check_mcap.py picks out 35 (174 company-months, 0.4%)."
)
PRICES_NOTES = (
    "  -> IV ranks almost like price volatility (+0.80 / +0.88): an IV-LEVEL\n"
    "     factor is mostly the low-volatility factor again, which does not work\n"
    "     at $10B+ (calibrate_survivors.py). IV must show something beyond it.\n"
    "  -> IV - HV is thin: median +1 vol point, positive only 55% of the time."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def words(name) -> set[str]:
    return set(WORDS.findall(str(name).lower())) - SKIP


def returned(s: pd.DataFrame) -> None:
    banner("STEP 1 - WHAT IB RETURNED, AND IS IT THE RIGHT COMPANY?")
    alive = s.last_month == s.last_month.max()
    print(pd.crosstab(s.status, alive.map({True: "still listed", False: "left"}), margins=True).to_string())
    ok = s[s.status != "no contract"].copy()
    ok["same"] = [bool(words(a) & words(b)) for a, b in zip(ok.fmp_name, ok.ib_name)]
    print(f"\nIB's name shares a word with FMP's: {ok.same.mean():.1%} of {len(ok):,}. The others:")
    print(ok.loc[~ok.same, ["ticker", "fmp_name", "ib_name"]].to_string(index=False))
    print(f"\nWhat to notice:\n{RETURNED_NOTES}")


def month_end_iv() -> pd.DataFrame:
    """Each company's last IV and HV of every month, and how many days old the IV is."""
    rows = []
    for f in BARS.glob("*.parquet"):
        b = pd.read_parquet(f)
        if "iv" not in b:                 # 'no iv': IB had volatility from prices only
            continue
        b["month"] = b.date.dt.to_period("M")
        iv = b.dropna(subset=["iv"]).groupby("month").last()
        m = pd.DataFrame({"iv": iv.iv, "iv_date": iv.date})
        m["hv"] = b.dropna(subset=["hv"]).groupby("month").hv.last()
        m["iv_days"] = b.dropna(subset=["iv"]).groupby("month").iv.size()
        m["stale_share"] = b.dropna(subset=["iv"]).groupby("month").iv.agg(lambda x: x.diff().eq(0).mean())
        rows.append(m.reset_index().assign(symbol=f.stem))
    return pd.concat(rows, ignore_index=True)


def coverage(m: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 2 - COVERAGE: $10B+ COMPANY-MONTHS WITH AN IV AT MONTH-END")
    p = pd.read_parquet(PANEL, columns=["symbol", "ticker", "month", "month_end", "mcap", "eligible", "in_study",
                                        "sector"])
    p = p[p.in_study & p.eligible & (p.mcap >= LARGE)]
    d = p.merge(m, on=["symbol", "month"], how="left")
    d["age"] = (d.month_end - d.iv_date).dt.days
    d["has_iv"] = d.iv.notna() & (d.age <= STALE_DAYS)
    by_year = d.groupby(d.month.dt.year).has_iv.mean()
    print(f"Company-months: {len(d):,}; with a fresh IV (<= {STALE_DAYS} days old): {d.has_iv.mean():.1%}")
    print("  by year: " + "  ".join(f"{y} {v:.1%}" for y, v in by_year.items()))
    print("  by sector: " + ", ".join(f"{k} {v:.0%}" for k, v in d.groupby("sector").has_iv.mean().sort_values().items()))
    miss = d[~d.has_iv]
    why = np.where(miss.iv.isna() & ~miss.symbol.isin(m.symbol), "no IB data at all",
                   np.where(miss.iv.isna(), "IB has data, not this month", "IV too old"))
    print("\nWhy the rest is missing:")
    print(pd.Series(why).value_counts().to_string())
    print(f"\nWhat to notice:\n{COVERAGE_NOTES}")
    return d


def values(d: pd.DataFrame) -> None:
    banner("STEP 3 - VALUES: RANGES, STALE PRINTS, JUNK")
    v = d[d.has_iv]
    q = v.iv.quantile([0, 0.001, 0.01, 0.25, 0.5, 0.75, 0.99, 0.999, 1])
    print("Month-end IV, quantiles:  " + "  ".join(f"{k:.1%} {x:.2f}" for k, x in q.items()))
    print(f"IV below 5% or above 300%: {((v.iv < 0.05) | (v.iv > 3)).sum():,} company-months")
    print(v.loc[(v.iv < 0.05) | (v.iv > 3), ["ticker", "month", "iv", "hv"]].head(15).to_string(index=False))
    print(f"\nMonths where >50% of daily IV prints equal the day before: {(v.stale_share > 0.5).mean():.2%}")
    print(v.loc[v.stale_share > 0.5, ["ticker", "month", "iv", "stale_share"]].head(10).to_string(index=False))
    print("\nHighest month-end IV (who they are):")
    print(v.nlargest(10, "iv")[["ticker", "month", "iv", "hv", "mcap"]].to_string(index=False,
          formatters={"mcap": lambda x: f"${x / 1e9:.0f}B"}))
    print(f"\nWhat to notice:\n{VALUES_NOTES}")


def versus_prices(d: pd.DataFrame) -> None:
    banner("STEP 4 - IV vs VOLATILITY FROM PRICES")
    vol = pd.read_parquet(P7, columns=["symbol", "month", "volatility_12m"])
    v = d[d.has_iv].merge(vol, on=["symbol", "month"], how="left")
    ic = lambda a, b: v.groupby("month").apply(lambda g: g[a].corr(g[b], method="spearman")).mean()
    print(f"Rank correlation within the month (average over months):")
    print(f"  IV vs IB's 30-day HV:       {ic('iv', 'hv'):+.2f}")
    print(f"  IV vs P7's 12-month vol:    {ic('iv', 'volatility_12m'):+.2f}")
    print(f"  HV vs P7's 12-month vol:    {ic('hv', 'volatility_12m'):+.2f}")
    spread = v.iv - v.hv
    print(f"\nIV - HV: median {spread.median():+.3f}, share positive {(spread > 0).mean():.0%}"
          f" (options usually price MORE volatility than the stock then shows)")
    print(f"\nWhat to notice:\n{PRICES_NOTES}")


def main() -> None:
    s = pd.read_parquet(STATUS)
    returned(s)
    m = month_end_iv()
    d = coverage(m)
    values(d)
    versus_prices(d)
    print("\nDONE.")


if __name__ == "__main__":
    main()
