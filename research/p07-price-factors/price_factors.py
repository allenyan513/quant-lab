"""
price_factors.py  (P7.4 - signals from DAILY prices, and how they fit with the rest)
====================================================================================
Reads P6's cached daily prices and the monthly panel - no API calls.

    python price_factors.py

    STEP 1  Daily signals: 12-month volatility and last month's biggest day
    STEP 2  Do they predict? Within-sector Rank IC, as in P6.4
    STEP 3  Different stories? Correlation with the fundamental factors

Two classic price anomalies:
    volatility  std of daily returns over the past 12 months. LOWER has been
                better - the low-volatility anomaly (Ang, Hodrick, Xing &
                Zhang 2006; Frazzini & Pedersen 2014)
    max day     the biggest one-day gain of the past month. LOWER has been
                better - investors overpay for lottery-like stocks (Bali,
                Cakici & Whitelaw 2011). P5 saw the same lottery tickets.
"""

from __future__ import annotations

import json
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p06-data"))
import validate  # noqa: E402  (P6.4's within-sector Rank IC)

PRICE_DIR = ROOT / "data" / "fmp_cache" / "historical-price-eod__dividend-adjusted"
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
OUT = ROOT / "data" / "p7"
FIRST_DAY = "2019-06-01"     # a year of history before the first signals the study needs
WINDOW, MIN_DAYS = 252, 120  # 12 months of trading days; at least half of them
# Daily data errors (a wrong print) would dominate a volatility: a day
# outside these bounds is treated as missing.
DAY_LOW, DAY_HIGH = -0.9, 3.0
CLEAN_FROM = pd.Period("2023-01", "M")

# Every factor's direction: +1 = higher is better (P2), -1 = lower.
PRICE = {"momentum_12_1": +1, "reversal_1m": -1, "volatility_12m": -1, "max_day_1m": -1}
FUNDAMENTAL = {"earnings_yield": +1, "return_on_capital": +1, "fcf_margin": +1, "profitable": +1,
               "share_issuance": -1, "dividend_yield": +1, "book_to_market": +1, "size": -1}

# What to notice, written AFTER running.
DAILY_NOTES = (
    "  -> Small stocks are far more volatile: a typical micro-cap swings 72% a\n"
    "     year and has a +7.3% best day each month; a large company 30% and\n"
    "     +3.4%. So low volatility will lean toward big companies."
)
IC_NOTES = (
    "  -> LOW VOLATILITY is the strongest single signal in the whole study:\n"
    "     IC +0.101 (t 5.6), +0.057 without micro-caps - above every profit\n"
    "     measure in both columns. Calm stocks beat jumpy ones, as Ang et al.\n"
    "     (2006) found: the 'risk' of volatility is not rewarded.\n"
    "  -> The lottery effect is there too: a low 'max day' +0.086. The two are\n"
    "     close cousins (correlation +0.64, STEP 3).\n"
    "  -> And it survives the split check: among PROFITABLE companies it has the\n"
    "     largest IC here (+0.035 vs ~+0.02 for the profit measures) - not just\n"
    "     'avoid loss-makers' in disguise. But noisier: t 1.9, against 3-4 for\n"
    "     share issuance and FCF margin inside the same group.\n"
    "  -> Momentum +0.047 (+0.021 without micro-caps); short-term reversal ~0."
)
CORR_NOTES = (
    "  -> Momentum is the most SEPARATE story: average |correlation| 0.19 with\n"
    "     the fundamental factors (they are 0.34 among themselves). It leans\n"
    "     toward profitable companies (+0.20) and AWAY from cheap ones (-0.31):\n"
    "     past winners are rarely value stocks. That is breadth for P9.\n"
    "  -> Low volatility is NOT separate: 0.40 on average - calm stocks are big\n"
    "     (-0.49 with the small-cap score) and profitable (+0.48). Part of it is\n"
    "     the quality story again; the split check in STEP 2 shows what is left.\n"
    "  -> Short-term reversal is independent (0.07) but has no signal here, so\n"
    "     it brings nothing."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ===========================================================================
# STEP 1 - DAILY SIGNALS
# ===========================================================================
def signals_for(item: tuple[str, list[Path]]) -> pd.DataFrame | None:
    """One symbol's daily prices -> its month-end volatility and max day."""
    symbol, paths = item
    rows = [r for p in paths for r in (json.loads(p.read_text())["data"] or [])
            if r.get("date", "") >= FIRST_DAY]
    if len(rows) < MIN_DAYS:
        return None
    d = pd.DataFrame(rows, columns=["date", "adjClose"])
    d["date"] = pd.to_datetime(d["date"])
    d["adjClose"] = pd.to_numeric(d["adjClose"], errors="coerce").astype(float)
    d = d[d["adjClose"] > 0].drop_duplicates("date").sort_values("date").set_index("date")
    r = d["adjClose"].pct_change()
    r = r.where(r.between(DAY_LOW, DAY_HIGH))
    vol = r.rolling(WINDOW, min_periods=MIN_DAYS).std() * np.sqrt(252)
    month = r.index.to_period("M")
    out = pd.DataFrame({"volatility_12m": vol.groupby(month).last(),
                        "max_day_1m": r.groupby(month).max(),
                        "days": r.groupby(month).count()})
    out["ticker"] = symbol
    return out.reset_index(names="month")


def daily_signals() -> pd.DataFrame:
    banner("STEP 1 - DAILY SIGNALS: 12-MONTH VOLATILITY AND LAST MONTH'S BIGGEST DAY")
    files: dict[str, list[Path]] = {}
    for path in PRICE_DIR.glob("*.json"):
        symbol = json.loads(path.read_text())["request"].split("symbol=")[1].split("&")[0]
        files.setdefault(symbol, []).append(path)
    with ProcessPoolExecutor(max_workers=8) as pool:
        parts = [x for x in pool.map(signals_for, files.items(), chunksize=50) if x is not None]
    s = pd.concat(parts, ignore_index=True)
    OUT.mkdir(parents=True, exist_ok=True)
    s.to_parquet(OUT / "daily_signals.parquet")
    print(f"Symbols with daily signals: {s['ticker'].nunique():,}; symbol-months: {len(s):,}")
    return s


def attach(s: pd.DataFrame) -> pd.DataFrame:
    """Put the daily signals on the panel: by the ticker the panel uses that
    month, so each company's signal comes from its own price series."""
    p = pd.read_parquet(PANEL)
    p = p.merge(s[["ticker", "month", "volatility_12m", "max_day_1m"]], on=["ticker", "month"],
                how="left")
    study = p[p["eligible"]]
    print(f"Eligible study company-months with a volatility: {study['volatility_12m'].notna().mean():.1%}"
          f", with a max day: {study['max_day_1m'].notna().mean():.1%}")
    by_size = study.groupby("size_group", observed=True)[["volatility_12m", "max_day_1m"]].median()
    print("\nMedian by size group (volatility a year; max day in a month):\n")
    print(by_size.to_string(formatters={"volatility_12m": "{:.0%}".format,
                                        "max_day_1m": "{:+.1%}".format}))
    if DAILY_NOTES:
        print(f"\nWhat to notice:\n{DAILY_NOTES}")
    return p


# ===========================================================================
# STEP 2 - DO THEY PREDICT?
# ===========================================================================
def predict(p: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 2 - DO THEY PREDICT? WITHIN-SECTOR RANK IC WITH NEXT MONTH'S RETURN")
    validate.DIRECTION = {**PRICE, **FUNDAMENTAL}          # reuse P6.4's machinery
    e = p[p["eligible"]]
    rows = {}
    # P2's split check: does a signal still work among PROFITABLE companies?
    # If not, it is mostly "avoid loss-makers" again.
    for label, sample in (("all eligible", e), ("without micro-caps", e[e["mcap"] >= 300e6]),
                          ("profitable only", e[e["profitable"] == 1])):
        ic = validate.monthly_ic(sample)
        n = ic.notna().sum()
        late = ic[ic.index >= CLEAN_FROM]
        rows[label] = pd.DataFrame({"mean IC": ic.mean(), "t-stat": ic.mean() / ic.std() * np.sqrt(n),
                                    "2023+": late.mean()})
    t = pd.concat(rows, axis=1).loc[list(PRICE) + list(FUNDAMENTAL)]
    print("Mean monthly IC, the theory's direction (volatility and max day: LOWER is\n"
          "better, so a positive IC means calm stocks did better):\n")
    print(t.to_string(float_format=lambda v: f"{v:+.3f}"))
    if IC_NOTES:
        print(f"\nWhat to notice:\n{IC_NOTES}")
    return t


# ===========================================================================
# STEP 3 - DIFFERENT STORIES?
# ===========================================================================
def stories(p: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - DIFFERENT STORIES? CORRELATION WITH THE FUNDAMENTAL FACTORS")
    e = p[p["eligible"]]
    names = list(PRICE) + list(FUNDAMENTAL)
    scores = e[names] * pd.Series({**PRICE, **FUNDAMENTAL})
    ranks = validate.sector_rank(scores, [e["month"], e["sector"]])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        corr = pd.DataFrame(np.nanmean(np.stack([
            g.corr(method="spearman").to_numpy() for _, g in ranks.groupby(e["month"])
        ]), axis=0), index=names, columns=names)
    print("Rank correlation of the SCORES (theory's direction), within sectors,\n"
          "mean over months - rows: price factors, columns: fundamental ones:\n")
    print(corr.loc[list(PRICE), list(FUNDAMENTAL)].to_string(float_format=lambda v: f"{v:+.2f}"))
    fund = corr.loc[list(FUNDAMENTAL), list(FUNDAMENTAL)].to_numpy()
    fund_avg = np.abs(fund[~np.eye(len(FUNDAMENTAL), dtype=bool)]).mean()
    print(f"\n  average |correlation| among the fundamental factors themselves: {fund_avg:.2f}")
    for f in PRICE:
        print(f"  {f:<15} average |correlation| with the fundamental ones: "
              f"{corr.loc[f, list(FUNDAMENTAL)].abs().mean():.2f}")
    print("\nAmong the price factors:\n")
    print(corr.loc[list(PRICE), list(PRICE)].to_string(float_format=lambda v: f"{v:+.2f}"))
    if CORR_NOTES:
        print(f"\nWhat to notice:\n{CORR_NOTES}")
    return corr


def main() -> None:
    s = daily_signals()
    p = attach(s)
    predict(p)
    stories(p)
    p[["date", "symbol", "ticker", "month", "volatility_12m", "max_day_1m"]].to_parquet(
        OUT / "panel_price_signals.parquet")


if __name__ == "__main__":
    main()
