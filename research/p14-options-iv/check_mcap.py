"""
check_mcap.py  (P14.1c - which "$10B+ companies" are not really $10B+?)
=======================================================================
check_iv.py found impossible large caps in P6's panel (DGLY $170B, NAKA
$305B): P6 still gets market cap wrong for some reverse-splitters, shells
and preferred shares. Here every company that is $10B+ in some study month
is checked against FMP's own daily market cap, and a HAND-PICKED list of
clearly fake ones is written for the IV study to leave out.

    python check_mcap.py           (~1,000 FMP requests the first time, cached after)

    STEP 1  FMP's daily market cap for every $10B+ company (cached)
    STEP 2  P6 vs FMP at each $10B+ month-end: how often do they disagree?
    STEP 3  The companies P6 makes $10B+ while FMP says far smaller
    STEP 4  The hand-picked exclusion list -> data/p14/fake_large.parquet

Hand-picked, not a rule: a rule ("FMP < 1/3 of P6") also catches real
companies whose FMP history is itself broken (FMP's market cap uses today's
share count for some SPACs). Each name on the list was looked at.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p06-data"))
import fmp  # noqa: E402

PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
PROFILES = ROOT / "data" / "p6" / "profiles.parquet"
OUT = ROOT / "data" / "p14"
FAKE = OUT / "fake_large.parquet"
LARGE = 1e10
START, END = "2020-12-01", "2026-09-30"
FAR_OFF = 3                   # P6 more than 3x FMP = a disagreement worth looking at

# STEP 4's list, filled in AFTER looking at STEP 3 - and at what STEP 3 does
# NOT catch: FMP's own history is wrong the same way for most of them (FUBO
# $204B in 2021-06, KZR $107B, GPUS $34B: today's share count times an old
# price), so FMP agreeing proves nothing. Each name below was judged from its
# price (a split-adjusted-looking price is a giveaway), reported shares x
# price, turnover, its size in other months, and what the company really was.
# Ticker as in the panel's $10B+ months.
SHARES = "a later share count or split-adjusted price: really < $5B"
FAKE_LARGE: dict[str, str] = {t: SHARES for t in [
    "ALGS", "ATAI", "AVCT", "BETR", "BNED", "CEI", "CTXR", "CYN", "DEN", "DGLY", "DRCT", "EROC", "FCEL",
    "FNCH", "FUBO", "GPUS", "GWH", "HSDT", "KLRS", "KZR", "MBIO", "MKFG", "MNTS", "NAKA", "NDRA", "NUKK",
    "RNAZ", "TNXP", "UP", "WKHS"]}
FAKE_LARGE |= {t: "a preferred share or baby bond's price, not the common's"
               for t in ["AQNA", "BIPH", "ENBA", "SBNYP"]}
FAKE_LARGE["QXO"] = "SilverSun, a tiny shell, until Jacobs' $4.5B arrived in 2024-06"
# Fake only before this month (the company really became $10B+ then).
FAKE_UNTIL = {"QXO": pd.Period("2024-06", "M")}


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def large_months() -> pd.DataFrame:
    p = pd.read_parquet(PANEL, columns=["symbol", "ticker", "month", "month_end", "mcap", "price",
                                        "eligible", "in_study"])
    big = p[p.in_study & p.eligible & (p.mcap >= LARGE)].copy()
    last = p[p.symbol.isin(big.symbol)].sort_values("month").groupby("symbol").ticker.last()
    big["last_ticker"] = big.symbol.map(last)
    return big


def fmp_mcaps(big: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 1 - FMP'S DAILY MARKET CAP FOR EVERY $10B+ COMPANY")
    rows = []
    firms = big.groupby("symbol")[["ticker", "last_ticker"]].last()
    for i, (cik, f) in enumerate(firms.iterrows(), 1):
        for t in dict.fromkeys([f.last_ticker, f.ticker]):          # latest ticker first, then the $10B+ one
            got = fmp.get("historical-market-capitalization", symbol=t, **{"from": START, "to": END})
            if got:
                rows += [(cik, t, r["date"], r.get("marketCap")) for r in got]
                break
        if i % 200 == 0:
            print(f"  {i:,} / {len(firms):,}  {fmp.progress()}", flush=True)
    m = pd.DataFrame(rows, columns=["symbol", "fmp_ticker", "date", "fmp_mcap"])
    m["date"] = pd.to_datetime(m.date)
    m["fmp_mcap"] = pd.to_numeric(m.fmp_mcap, errors="coerce")
    m = m[m.fmp_mcap > 0]
    print(f"Companies with an FMP market cap history: {m.symbol.nunique():,} of {len(firms):,}  {fmp.progress()}")
    return m


def compare(big: pd.DataFrame, m: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 2 - P6 vs FMP AT EACH $10B+ MONTH-END")
    m = m.sort_values("date")
    d = pd.merge_asof(big.sort_values("month_end"), m.rename(columns={"date": "fmp_date"}),
                      left_on="month_end", right_on="fmp_date", by="symbol",
                      tolerance=pd.Timedelta(days=7), direction="backward")
    d["ratio"] = d.mcap / d.fmp_mcap
    print(f"$10B+ company-months: {len(d):,}; with an FMP market cap that week: {d.fmp_mcap.notna().mean():.1%}")
    r = d.ratio.dropna()
    print("P6 / FMP, quantiles:  " + "  ".join(f"{k:.1%} {x:.2f}" for k, x in r.quantile(
        [0.001, 0.01, 0.05, 0.5, 0.95, 0.99, 0.999]).items()))
    print(f"P6 more than {FAR_OFF}x FMP: {(r > FAR_OFF).sum():,} company-months; "
          f"FMP below $10B by more than {FAR_OFF}x: {(d.fmp_mcap < LARGE / FAR_OFF).sum():,}")
    return d


def suspects(d: pd.DataFrame) -> None:
    banner(f"STEP 3 - P6 SAYS $10B+, FMP SAYS FAR SMALLER (> {FAR_OFF}x) OR HAS NOTHING")
    names = pd.read_parquet(PROFILES).drop_duplicates("cik").set_index("cik").companyName
    d = d.assign(off=(d.ratio > FAR_OFF), none=d.fmp_mcap.isna())
    f = d.groupby("symbol").agg(ticker=("ticker", "last"), months=("month", "size"), first=("month", "min"),
                                off=("off", "sum"), none=("none", "sum"), p6=("mcap", "median"),
                                fmp=("fmp_mcap", "median"), price=("price", "median"))
    f["name"] = names.reindex(f.index).str[:32]
    f = f[(f.off > 0) | (f.none == f.months)]
    pd.set_option("display.width", 250)
    print(f.sort_values(["off", "none"], ascending=False).to_string(formatters={
        "p6": lambda x: f"${x / 1e9:.0f}B", "fmp": lambda x: f"${x / 1e9:.1f}B", "price": "{:.2f}".format}))


def write_list(big: pd.DataFrame) -> None:
    banner("STEP 4 - THE HAND-PICKED EXCLUSION LIST")
    fake = big[big.ticker.isin(FAKE_LARGE)].copy()
    until = fake.ticker.map(FAKE_UNTIL)
    fake = fake[until.isna() | (fake.month < until)]
    fake["reason"] = fake.ticker.map(FAKE_LARGE)
    missing = set(FAKE_LARGE) - set(fake.ticker)
    assert not missing, f"not in the $10B+ panel: {missing}"
    print(f"{fake.symbol.nunique()} companies, {len(fake)} of {len(big):,} $10B+ company-months "
          f"({len(fake) / len(big):.2%}); at most {fake.groupby('month').size().max()} in one month")
    for reason, g in fake.groupby("reason"):
        print(f"\n{reason}:")
        print("  " + "  ".join(f"{t} {n}" for t, n in g.groupby("ticker").size().items()))
    fake[["symbol", "month", "ticker", "reason"]].to_parquet(FAKE, index=False)
    print(f"\nSaved {FAKE.relative_to(ROOT)}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    big = large_months()
    m = fmp_mcaps(big)
    d = compare(big, m)
    suspects(d)
    if FAKE_LARGE:
        write_list(big)
    print("\nDONE.")


if __name__ == "__main__":
    main()
