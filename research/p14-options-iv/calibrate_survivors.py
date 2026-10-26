"""
calibrate_survivors.py  (P14.2 - how much does 'survivors only' bend a volatility factor?)
==========================================================================================
No API calls: P6's monthly panel and P7's price-based volatility, both of
which INCLUDE the companies that later left the market.

    python calibrate_survivors.py

IB only has the companies still listed today (P14.0), so every IV result
will be computed on survivors. Here the same question is asked of a factor
we can compute for everyone - P7's 12-month price volatility, the price
twin of 'implied volatility level' - once on all companies and once on the
survivors only. The gap is the bias the IV study will carry.

    STEP 1  Who leaves the $10B+ universe, when, and why
    STEP 2  Where the leavers sit: which volatility fifth?
    STEP 3  The same test twice: all companies vs survivors only

Universe: eligible and $10B+ at the month-end, 2021-01 .. 2026-08 (returns
to 2026-09). Survivor = still has a price in the panel's last month, 2026-09.
LONG-ONLY view as in P10: each fifth equal-weighted, minus the equal-weighted
benchmark of the SAME universe (all, or survivors only).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p08-single-factor"))
import single_factor as sf  # noqa: E402  (newey_west_se)

PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
P7 = ROOT / "data" / "p7" / "panel_price_signals.parquet"
LARGE = 1e10
LAGS = 3
PERIODS = {"2021-01 .. 2026-08": "2021-01", "2023-01 .. 2026-08": "2023-01"}

# What to notice, written AFTER running.
LEAVE_NOTES = (
    "  -> 94 of 1,032 left, and 84 of them were BOUGHT (ATVI, TWTR, VMW, PXD),\n"
    "     not killed: their months return ~0% on average, below survivors'\n"
    "     +0.76% but nothing like the -4.3% of the 9 forced exits (FRC, SIVB).\n"
    "  -> The gap shrinks every year (7.6% of 2021's months, 0.7% of 2026's):\n"
    "     a survivor sample is a fair sample of the recent past only."
)
SIT_NOTES = (
    "  -> Bought companies lean volatile (54% in Q4-Q5): targets are often\n"
    "     mid-sized growth names. The forced exits lean CALM (62% in Q1-Q2):\n"
    "     FRC and SIVB were quiet banks until the month they collapsed - a\n"
    "     12-month volatility does not see a bank run coming.\n"
    "  -> Still, at most 5.3% of any fifth's months is missing: no fifth\n"
    "     loses a big share of its companies."
)
TWICE_NOTES = (
    "  -> The bias is tiny: survivors-only moves the IC by -0.002 / -0.004 and\n"
    "     every fifth by under 0.05% a month, except the wildest fifth since\n"
    "     2023 (+0.09%: dropping the bought-out volatile names flatters it).\n"
    "     The fifth a long-only portfolio would hold, Q1, moves -0.02%.\n"
    "  -> So for $10B+, long-only, an IV result on survivors can be read\n"
    "     almost at face value; treat ~0.1% a month as the error bar from\n"
    "     survivorship, smaller than the noise (Q1 NW t ~ -0.7 / -1.6).\n"
    "  -> Side result: LOW volatility does not work among $10B+ companies\n"
    "     (IC +0.014, t 0.5; since 2023 the WILDEST fifth won, +0.9% a month).\n"
    "     P7's +0.117 lived in small stocks. The IV factors must beat that\n"
    "     baseline, not P7's."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def load() -> pd.DataFrame:
    full = pd.read_parquet(PANEL, columns=["date", "symbol", "ticker", "month", "mcap", "eligible", "in_study",
                                           "delist", "ret_next"])
    end = full.date.max()
    last_seen = full.groupby("symbol").date.max()
    reason = full[full.delist != ""].groupby("symbol").delist.last()
    vol = pd.read_parquet(P7, columns=["symbol", "month", "volatility_12m"])
    d = full[full.in_study & full.eligible & (full.mcap >= LARGE) & full.ret_next.notna()].copy()
    d = d.merge(vol, on=["symbol", "month"], how="left")
    d["survivor"] = d.symbol.map(last_seen).eq(end)
    d["reason"] = d.symbol.map(reason).fillna("still listed").where(~d.survivor, "survivor")
    d.loc[~d.survivor & d.reason.eq("still listed"), "reason"] = "other"
    # Fifths of volatility within each month: 1 = calmest, 5 = most volatile
    d["fifth"] = d.groupby("month").volatility_12m.transform(lambda v: np.ceil(v.rank(pct=True) * 5)).clip(1, 5)
    return d


def who_leaves(d: pd.DataFrame) -> None:
    banner("STEP 1 - WHO LEAVES THE $10B+ UNIVERSE, WHEN, AND WHY")
    firms = d.groupby("symbol").agg(survivor=("survivor", "first"), reason=("reason", "first"))
    print(f"Companies: {len(firms):,}; survivors {firms.survivor.sum():,}; left {(~firms.survivor).sum():,}")
    print(firms[~firms.survivor].reason.value_counts().to_string())
    by_year = d.groupby(d.date.dt.year).survivor.agg(lambda s: 1 - s.mean())
    print("\nShare of each year's company-months that belong to a later leaver:")
    print("  " + "  ".join(f"{y} {v:.1%}" for y, v in by_year.items()))
    r = d.groupby("reason").ret_next.agg(["count", "mean", "median"])
    print("\nNext-month return by what later happened (all their $10B+ months):")
    print(r.to_string(formatters={"count": "{:,}".format, "mean": "{:+.2%}".format, "median": "{:+.2%}".format}))
    print(f"\nWhat to notice:\n{LEAVE_NOTES}")


def where_leavers_sit(d: pd.DataFrame) -> None:
    banner("STEP 2 - WHERE THE LEAVERS SIT: WHICH VOLATILITY FIFTH?")
    v = d[d.fifth.notna()]
    share = pd.crosstab(v.reason, v.fifth, normalize="index")
    share.columns = [f"Q{int(c)}" for c in share.columns]
    print("Share of each group's company-months in each fifth (Q1 calmest; 20% each = no tilt):\n")
    print(share.to_string(float_format="{:.0%}".format))
    leave = v.groupby("fifth").survivor.agg(lambda s: 1 - s.mean())
    print("\nShare of each fifth's company-months that belong to a later leaver:")
    print("  " + "  ".join(f"Q{int(q)} {x:.1%}" for q, x in leave.items()))
    print(f"\nWhat to notice:\n{SIT_NOTES}")


def test(d: pd.DataFrame) -> pd.DataFrame:
    """Monthly rank IC of LOW volatility, and each fifth's return minus the EW benchmark."""
    d = d[d.fifth.notna()]
    ic = d.groupby("month").apply(lambda g: (-g.volatility_12m).corr(g.ret_next, method="spearman"))
    bench = d.groupby("month").ret_next.mean()
    q = d.groupby(["month", "fifth"]).ret_next.mean().unstack()
    active = q.sub(bench, axis=0)
    return pd.concat([ic.rename("IC"), active.add_prefix("Q")], axis=1)


def twice(d: pd.DataFrame) -> None:
    banner("STEP 3 - THE SAME TEST TWICE: ALL COMPANIES vs SURVIVORS ONLY")
    print("Factor: LOW 12-month price volatility (P7). Fifths: Q1 calmest .. Q5 wildest.")
    print("Active = fifth's EW return minus the EW benchmark of the same universe, % a month.\n")
    runs = {"all": test(d), "survivors": test(d[d.survivor])}
    for label, start in PERIODS.items():
        rows = {}
        for name, t in runs.items():
            t = t[t.index >= pd.Period(start, "M")]
            row = {"IC": t.IC.mean(), "IC NW t": t.IC.mean() / sf.newey_west_se(t.IC, LAGS)}
            for c in [c for c in t if c.startswith("Q")]:
                row[f"{c[:2]} active"] = t[c].mean() * 100
            row["Q1 NW t"] = t["Q1.0"].mean() / sf.newey_west_se(t["Q1.0"], LAGS)
            rows[name] = row
        out = pd.DataFrame(rows).T
        out.loc["survivors - all"] = out.loc["survivors"] - out.loc["all"]
        out.loc["survivors - all", ["IC NW t", "Q1 NW t"]] = np.nan
        print(f"{label} ({len(t)} months)")
        print(out.to_string(float_format="{:+.3f}".format, na_rep=""))
        print()
    print(f"What to notice:\n{TWICE_NOTES}\n")


def main() -> None:
    d = load()
    print(f"$10B+ company-months with a next-month return: {len(d):,} "
          f"({d.month.min()} .. {d.month.max()}); with a volatility: {d.volatility_12m.notna().mean():.1%}")
    who_leaves(d)
    where_leavers_sit(d)
    twice(d)
    print("DONE.")


if __name__ == "__main__":
    main()
