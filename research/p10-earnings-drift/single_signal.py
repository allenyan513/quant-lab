"""
single_signal.py  (P10.3 - the report card of the three earnings signals)
==========================================================================
No API calls: reads the monthly signals of build_signals.py and, through
P8, the monthly panel with the 18 factors.

    python single_signal.py

    STEP 1  Do they predict? IC by size of company, next to the best old factors
    STEP 2  How long does the drift last? IC by the age of the announcement
    STEP 3  What would they have earned? Fifths, costs, long-only among $1B+

Measured exactly as P8 measured the 18 factors: each month, rank the signal
and next month's return within (month, sector), correlate the ranks.
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p06-data"))
sys.path.insert(0, str(ROOT / "research" / "p08-single-factor"))
import single_factor as sf  # noqa: E402  (P8: panel loading, Newey-West, trading costs)
import validate  # noqa: E402

OUT = ROOT / "data" / "p10"
SIGNALS = ["SUE", "rev_surprise", "EAR"]
OLD = ["volatility_12m", "return_on_capital"]          # P8's strongest, for scale
# A (month, sector) group needs 10 stocks, not 30: among $10B+ companies some
# sectors have fewer than 30 (as in P9.7).
validate.MIN_GROUP = 10
CLEAN_FROM = sf.CLEAN_FROM
AGES = [(0, 30), (31, 60), (61, 90), (91, 120)]

# What to notice, written AFTER running.
IC_NOTES = (
    "  -> SUE does NOT fade with company size: IC +0.026 among all stocks,\n"
    "     +0.022 among $1B+ and +0.023 among $10B+ (t 3.1). Every old factor\n"
    "     fades: low volatility +0.101 -> +0.021 (t 0.9), return on capital\n"
    "     +0.085 -> +0.024. Among the biggest companies SUE is as strong as\n"
    "     the best old factor - the first signal in this project that is.\n"
    "  -> Revenue surprise and EAR behave like the old factors: real among\n"
    "     small stocks, ~0 among $10B+ (EAR even -0.007).\n"
    "  -> SUE is positive in all 6 years but weaker lately: +0.058 in 2021,\n"
    "     +0.008 in 2025; 2023 on, +0.018 among $1B+.\n"
    "  -> Small IC, by design: SUE is ONE quarterly number per company. 0.023\n"
    "     is about a quarter of low volatility's IC among all stocks - its\n"
    "     value is WHERE it works, not how much."
)
AGE_NOTES = (
    "  -> The drift is a two-month story: SUE's IC is +0.043 in the month\n"
    "     after the announcement, +0.027 in the second, +0.007 in the third\n"
    "     (all stocks). Among $1B+: +0.033, +0.036, then +0.006.\n"
    "  -> The 91-120 day group is small (321 stocks, 152 among $1B+ - late\n"
    "     filers) and noisy; its numbers jump around.\n"
    "  -> So SUE wants FRESH announcements - unlike the slow fundamentals\n"
    "     (P8: ~90% of the IC left after 6 months). Quarterly rebalancing,\n"
    "     which suited the old factors, would use it half stale."
)
MONEY_NOTES = (
    "  -> Among ALL stocks SUE's spread (+0.89%, t 4.1) is eaten by trading:\n"
    "     24% turnover a month, much of it in micro-caps at 1.5% a side - net 0.\n"
    "  -> Among big companies it survives, because trading them is cheap:\n"
    "     net +0.26% ($1B+) and +0.47% ($10B+) a month long-short.\n"
    "  -> And for the LONG-ONLY investor of 9.7: Q5 by SUE beat the\n"
    "     equal-weighted $10B+ universe by +0.45% a month after costs (t 3.3),\n"
    "     the $1B+ one by +0.26% (t 2.0). Unlike the old factors, whose money\n"
    "     was in the short leg, SUE's long leg carries most of it (+0.48 vs\n"
    "     +0.22 among $10B+): companies that beat keep rising.\n"
    "  -> Return on capital ALONE also beats the $10B+ universe long-only\n"
    "     (+0.29%, t 3.0) - 9.7's composite failed partly because it leaned on\n"
    "     low volatility, which does nothing there (-0.07%).\n"
    "  -> EAR loses money among big companies (-0.27% long-only, t -2.2):\n"
    "     a big price jump on the news tends to partly REVERSE, not drift.\n"
    "  -> Caution: 3 signals x 3 universes x several measures were looked at,\n"
    "     on 2021-2026 including 2021 (SUE's best year). t 3.3 is promising,\n"
    "     not proof (Harvey, Liu & Zhu ask for t > 3). 10.5's walk-forward\n"
    "     test on 2023 on is the real judge."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def load() -> pd.DataFrame:
    e = sf.load()
    # The panel already has 'revenue' (the statements' own), so the surprise is renamed.
    s = pd.read_parquet(OUT / "signals_monthly.parquet", columns=["symbol", "month", "age", "SUE", "revenue", "EAR"])
    s = s.rename(columns={"revenue": "rev_surprise"})
    e = e.merge(s, on=["symbol", "month"], how="left")
    for f in OLD:                                       # theory's direction, as P8
        e[f] = e[f] * sf.DIRECTION[f]
    return e


UNIVERSES = {
    "all eligible": lambda e: e,
    "no micro ($300M+)": lambda e: e[e["mcap"] >= 300e6],
    "$1B+": lambda e: e[e["mcap"] >= 1e9],
    "$10B+": lambda e: e[e["mcap"] >= 10e9],
}


def ic_series(e: pd.DataFrame, col: str, keys: list[str] = ("month", "sector")) -> pd.Series:
    d = e[e[col].notna() & e["ret_next"].notna()].reset_index(drop=True)
    k = [d[c] for c in keys]
    x = validate.sector_rank(d[[col]], k)[col]
    y = validate.sector_rank(d[["ret_next"]], k)["ret_next"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.Series({m: x.loc[i].corr(y.loc[i], method="spearman")
                          for m, i in d.groupby("month").groups.items()}).dropna()


# ===========================================================================
# STEP 1 - DO THEY PREDICT?
# ===========================================================================
def predict(e: pd.DataFrame) -> None:
    banner("STEP 1 - DO THEY PREDICT? IC BY SIZE OF COMPANY, NEXT TO THE BEST OLD FACTORS")
    rows = {}
    for name, pick in UNIVERSES.items():
        u = pick(e)
        for col in SIGNALS + OLD:
            ic = ic_series(u, col)
            rows[(col, name)] = f"{ic.mean():+.3f} ({ic.mean() / sf.newey_west_se(ic, 3):+.1f})"
    t = pd.Series(rows).unstack()[list(UNIVERSES)]
    t = t.loc[SIGNALS + OLD]
    print("Mean monthly within-sector IC with next month's return, 2021-01 .. 2026-08\n"
          "(Newey-West t). Each universe is ranked on its own. Last two rows: P8's\n"
          "strongest old factors, in theory's direction.\n")
    print(t.to_string())
    rows = {}
    for col in SIGNALS + OLD:
        ic = ic_series(e, col)
        by = ic.groupby(ic.index.year).mean()
        rows[col] = {**{str(y): v for y, v in by.items()}, "years > 0": f"{(by > 0).sum()}/{len(by)}",
                     "2023+": ic[ic.index >= CLEAN_FROM].mean(),
                     "$1B+, 2023+": (lambda s: s[s.index >= CLEAN_FROM].mean())(ic_series(e[e['mcap'] >= 1e9], col))}
    t = pd.DataFrame(rows).T
    print("\nBy year (all eligible), and 2023 on:\n")
    print(t.to_string(formatters={c: (lambda v: f"{v:+.3f}") for c in t.columns if c != "years > 0"}))
    if IC_NOTES:
        print(f"\nWhat to notice:\n{IC_NOTES}")


# ===========================================================================
# STEP 2 - HOW LONG DOES THE DRIFT LAST?
# ===========================================================================
def drift(e: pd.DataFrame) -> None:
    banner("STEP 2 - HOW LONG DOES THE DRIFT LAST? IC BY THE AGE OF THE ANNOUNCEMENT")
    rows = {}
    for name in ("all eligible", "$1B+"):
        u = UNIVERSES[name](e)
        for lo, hi in AGES:
            part = u[u["age"].between(lo, hi)]
            for col in SIGNALS:
                # Ranked within the month only: one age bucket holds too few
                # stocks per sector.
                ic = ic_series(part, col, keys=["month"])
                rows[(name, f"{lo}-{hi} days")] = rows.get((name, f"{lo}-{hi} days"), {})
                rows[(name, f"{lo}-{hi} days")][col] = ic.mean()
            rows[(name, f"{lo}-{hi} days")]["stocks / month"] = part.groupby("month").size().mean()
    t = pd.DataFrame(rows).T
    t.index.names = ["universe", "announced"]
    print("Company-months split by how long ago the last announcement was (at the\n"
          "month's end); IC with next month's return within each group, ranked\n"
          "within the month (a group is too small to rank inside sectors).\n")
    print(t.to_string(formatters={**{c: "{:+.3f}".format for c in SIGNALS}, "stocks / month": "{:,.0f}".format}))
    if AGE_NOTES:
        print(f"\nWhat to notice:\n{AGE_NOTES}")


# ===========================================================================
# STEP 3 - WHAT WOULD THEY HAVE EARNED?
# ===========================================================================
def fifths_money(u: pd.DataFrame, col: str) -> dict:
    d = u[u[col].notna()].reset_index(drop=True)
    x = validate.sector_rank(d[[col]], [d["month"], d["sector"]])[col]
    q = np.ceil(x * 5).clip(1, 5)
    r = pd.DataFrame({"month": d["month"], "q": q, "r": d["ret_next"]}).dropna()
    by = r.groupby(["month", "q"])["r"].mean().unstack()
    med = r.groupby(["month", "q"])["r"].median().unstack()
    by["all"] = r.groupby("month")["r"].mean()
    ok = d["ret_next"].notna()
    long = sf.leg_trading(d[ok], (q == 5)[ok])
    short = sf.leg_trading(d[ok], (q == 1)[ok])
    ls = (by[5] - by[1]).loc[long.index]
    net = ls - long["cost"] - short["cost"] - sf.BORROW_FEE / 12
    lo = (by[5] - by["all"]).loc[long.index] - long["cost"]
    return {"Q5-Q1": ls.mean(), "NW t": ls.mean() / sf.newey_west_se(ls, 3),
            "median Q5-Q1": (med[5] - med[1]).mean(), "long leg": (by[5] - by["all"]).mean(),
            "short leg": (by["all"] - by[1]).mean(), "turnover": (long["turnover"].mean() + short["turnover"].mean()) / 2,
            "net": net.mean(), "Q5 net vs all": lo.mean(), "Q5 vs all t": lo.mean() / sf.newey_west_se(lo, 3)}


def money(e: pd.DataFrame) -> None:
    banner("STEP 3 - WHAT WOULD THEY HAVE EARNED? FIFTHS, COSTS, LONG-ONLY AMONG $1B+")
    rows = {}
    for name in ("all eligible", "$1B+", "$10B+"):
        u = UNIVERSES[name](e)
        for col in SIGNALS + OLD:
            rows[(name, col)] = fifths_money(u, col)
    t = pd.DataFrame(rows).T
    t.index.names = ["universe", "signal"]
    pct = lambda v: f"{v * 100:+.2f}"
    print("Sector-neutral fifths, equal-weighted, rebalanced monthly, 2021-02 .. 2026-09\n"
          "returns, % a month. net = Q5-Q1 after P5's costs and the 2% borrow fee.\n"
          "'Q5 net vs all': long-only Q5 after costs minus the universe's average\n"
          "(the long-only investor's question, 9.7).\n")
    print(t.to_string(formatters={"Q5-Q1": pct, "NW t": "{:+.1f}".format, "median Q5-Q1": pct,
                                  "long leg": pct, "short leg": pct, "turnover": "{:.0%}".format,
                                  "net": pct, "Q5 net vs all": pct, "Q5 vs all t": "{:+.1f}".format}))
    if MONEY_NOTES:
        print(f"\nWhat to notice:\n{MONEY_NOTES}")


def main() -> None:
    e = load()
    predict(e)
    drift(e)
    money(e)


if __name__ == "__main__":
    main()
