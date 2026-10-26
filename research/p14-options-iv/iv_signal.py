"""
iv_signal.py  (P14.3b - do implied-volatility signals pick better $10B+ stocks?)
===============================================================================
No API calls: build_iv_signals.py's monthly signals, P6's panel (through P8),
P7's price volatility and P10's earnings surprise.

    python iv_signal.py

    STEP 1  Do they predict? Monthly IC, next to low volatility and SUE
    STEP 2  What would a long-only investor have earned? Fifths vs both benchmarks
    STEP 3  Anything new? Together with low volatility, SUE and momentum

Universe (Allen's scope, 10/25): eligible companies worth $10B+ at the
month-end, with a fresh IV from IB (so: survivors - calibrate_survivors.py
puts that bias at ~0.1% a month), minus check_mcap.py's fake large caps.
Decisions 2021-01 .. 2026-08, returns 2021-02 .. 2026-09; every result also
from 2023 on. Ranked within (month, sector) as P8-P12, groups of 10+.

Every signal is turned so that HIGH = predicted better, in the direction
the papers give (build_iv_signals.py) - fixed before running:
    low_iv, low_iv_rv, low_d_iv, low_iv_excess, and for scale
    low_vol (P7's 12-month volatility) and SUE (P10).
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
import single_factor as sf  # noqa: E402  (P8: panel, Newey-West, trading costs)
import validate  # noqa: E402

OUT = ROOT / "data" / "p14"
P10 = ROOT / "data" / "p10"
LARGE = 1e10
LAGS = 3
validate.MIN_GROUP = 10            # some sectors have fewer than 30 companies worth $10B+ (P9.7)
CLEAN_FROM = sf.CLEAN_FROM         # 2023-01
IV_SIGNALS = ["low_iv", "low_iv_rv", "low_d_iv", "low_iv_excess"]
REFERENCE = ["low_vol", "SUE"]
SIGNALS = IV_SIGNALS + REFERENCE
CONTROLS = ["low_vol", "SUE", "momentum_12_1"]

# What to notice, written AFTER running.
IC_NOTES = (
    "  -> None of the four IV signals predicts among $10B+: ICs -0.005 ..\n"
    "     +0.020, no |t| above 1.0, from 2021 or from 2023. Half the years\n"
    "     positive - coin flips.\n"
    "  -> IV level moves with low volatility year by year (+0.096 / +0.071 in\n"
    "     2021, negative in 2024-25): it IS low volatility, which does not\n"
    "     work here either (calibrate_survivors.py).\n"
    "  -> IV - RV and the change in IV, the papers' strongest, are ~0 (-0.005,\n"
    "     -0.001). They studied all optionable stocks, 1996 to the 2000s;\n"
    "     among today's giants, with the deepest options markets, what the\n"
    "     options know looks priced already.\n"
    "  -> SUE on the SAME companies and months: +0.023 (t 3.0), 6/6 years.\n"
    "     The test finds a signal when there is one."
)
MONEY_NOTES = (
    "  -> No IV signal's best fifth beats even the equal-weighted universe\n"
    "     after costs (-0.07 .. -0.18% a month from 2021). Against the\n"
    "     size-weighted one all lose about 0.5% a month (t -1.3 .. -3.1).\n"
    "  -> The change in IV and IV - RV are also expensive: 72-93% of the\n"
    "     fifth is replaced every month.\n"
    "  -> Since 2023 the HIGHEST-IV fifth (Q1 of low_iv) beat the universe by\n"
    "     +0.50% a month - the 'wildest won' of price volatility again. Not a\n"
    "     reason to flip the sign afterwards: one regime (the rally led by\n"
    "     volatile big tech), IC only -0.007.\n"
    "  -> SUE's Q5: +0.46% net vs equal-weighted (t 3.5), P10.5's +0.51%\n"
    "     (t 2.9) reproduced - and +0.06% (t 0.3) vs size-weighted: the\n"
    "     benchmark trap is still there."
)
NEW_NOTES = (
    "  -> Next to low volatility, SUE and momentum nothing changes: every IV\n"
    "     slope stays within -0.001 .. +0.010, |t| 0.7 or less. Nothing was\n"
    "     hidden by the controls, and nothing new is added to them.\n"
    "  -> In the joint regression only SUE has t > 2 (+0.018, t 2.5).\n"
    "  -> P14's answer: IB's 30-day implied volatility does not help pick\n"
    "     $10B+ stocks long-only, as a level, a spread or a change. Untested\n"
    "     because IB has no history of them: skew, put vs call IV, option\n"
    "     volume (Xing-Zhang-Zhao, Cremers-Weinbaum, Johnson-So)."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def load() -> pd.DataFrame:
    e = sf.load()
    e = e[e.in_study & (e.mcap >= LARGE) & e.ret_next.notna()]
    fake = pd.read_parquet(OUT / "fake_large.parquet")
    n0 = len(e)
    e = e.merge(fake[["symbol", "month"]], how="left", indicator=True)
    e = e[e.pop("_merge") == "left_only"]
    iv = pd.read_parquet(OUT / "iv_monthly.parquet")
    sue = pd.read_parquet(P10 / "signals_monthly.parquet", columns=["symbol", "month", "SUE"])
    e = e.merge(iv, on=["symbol", "month"], how="left").merge(sue, on=["symbol", "month"], how="left")
    n1 = len(e)
    e = e[e.iv.notna()].reset_index(drop=True)
    for s in ["iv", "iv_rv", "d_iv", "iv_excess"]:
        e[f"low_{s}"] = -e[s]
    e["low_vol"] = -e.volatility_12m
    print(f"$10B+ company-months with a next-month return: {n0:,}; minus fake large caps: {n1:,};"
          f" with a fresh IV: {len(e):,} ({len(e) / n1:.1%})")
    print(f"Companies per month: median {e.groupby('month').size().median():.0f}; "
          f"{e.month.min()} .. {e.month.max()}")
    return e


def ranks(e: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    return validate.sector_rank(e[cols], [e.month, e.sector])


def ic_series(e: pd.DataFrame, col: str) -> pd.Series:
    d = e[e[col].notna()].reset_index(drop=True)
    r = ranks(d, [col, "ret_next"])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.Series({m: r[col].loc[i].corr(r.ret_next.loc[i], method="spearman")
                          for m, i in d.groupby("month").groups.items()}).dropna()


def t_stat(x: pd.Series) -> float:
    return x.mean() / sf.newey_west_se(x, LAGS)


# ===========================================================================
# STEP 1 - DO THEY PREDICT?
# ===========================================================================
def predict(e: pd.DataFrame) -> None:
    banner("STEP 1 - DO THEY PREDICT? MONTHLY IC, NEXT TO LOW VOLATILITY AND SUE")
    rows = {}
    for col in SIGNALS:
        ic = ic_series(e, col)
        late = ic[ic.index >= CLEAN_FROM]
        by = ic.groupby(ic.index.year).mean()
        rows[col] = {"IC": ic.mean(), "NW t": t_stat(ic), "2023+": late.mean(), "2023+ t": t_stat(late),
                     **{str(y): v for y, v in by.items()}, "years > 0": f"{(by > 0).sum()}/{len(by)}"}
    t = pd.DataFrame(rows).T
    print("Mean monthly within-sector rank IC with next month's return (Newey-West t,\n"
          f"{LAGS} lags). High = the direction the papers predict.\n")
    print(t.to_string(formatters={c: (lambda v, c=c: f"{v:+.1f}" if "t" in c.split() else f"{v:+.3f}")
                                  for c in t.columns if c != "years > 0"}))
    if IC_NOTES:
        print(f"\nWhat to notice:\n{IC_NOTES}")


# ===========================================================================
# STEP 2 - WHAT WOULD A LONG-ONLY INVESTOR HAVE EARNED?
# ===========================================================================
def fifths(e: pd.DataFrame, col: str) -> pd.DataFrame:
    """Each month: every fifth's equal-weighted return, Q5's cost, and both benchmarks."""
    d = e[e[col].notna()].reset_index(drop=True)
    q = np.ceil(ranks(d, [col])[col] * 5).clip(1, 5)
    r = pd.DataFrame({"month": d.month, "q": q, "r": d.ret_next, "w": d.mcap}).dropna()
    by = r.groupby(["month", "q"]).r.mean().unstack()
    by.columns = [f"Q{int(c)}" for c in by.columns]
    by["EW"] = d.groupby("month").ret_next.mean()
    by["VW"] = d.groupby("month")[["ret_next", "mcap"]].apply(lambda g: np.average(g.ret_next, weights=g.mcap))
    cost = sf.leg_trading(d, q == 5)
    by["Q5 cost"] = cost.cost
    by["Q5 turnover"] = cost.turnover
    return by.iloc[1:]                                     # the first month only sets up Q5


def money(e: pd.DataFrame) -> None:
    banner("STEP 2 - WHAT WOULD A LONG-ONLY INVESTOR HAVE EARNED? FIFTHS vs BOTH BENCHMARKS")
    pct = lambda v: f"{v * 100:+.2f}"
    for label, start in [("2021-02 .. 2026-09", None), ("2023-02 .. 2026-09", CLEAN_FROM)]:
        rows = {}
        for col in SIGNALS:
            by = fifths(e, col)
            if start is not None:
                by = by[by.index >= start]
            row = {f"Q{k} - EW": (by[f"Q{k}"] - by.EW).mean() for k in range(1, 6)}
            net_ew = by.Q5 - by["Q5 cost"] - by.EW
            net_vw = by.Q5 - by["Q5 cost"] - by.VW
            rows[col] = {**row, "Q5 net - EW": net_ew.mean(), "t": t_stat(net_ew),
                         "Q5 net - VW": net_vw.mean(), "t ": t_stat(net_vw),
                         "turnover": by["Q5 turnover"].mean()}
        t = pd.DataFrame(rows).T
        print(f"{label} ({len(by)} months). % a month. Q1..Q5 = sector-neutral fifths (Q5 =\n"
              "predicted best), equal-weighted, minus the equal-weighted universe (EW).\n"
              "'Q5 net': Q5 after P5's trading costs. VW = the universe size-weighted\n"
              "(what an index fund holds - P10's benchmark trap).\n")
        print(t.to_string(formatters={**{c: pct for c in t.columns if "-" in c},
                                      "t": "{:+.1f}".format, "t ": "{:+.1f}".format, "turnover": "{:.0%}".format}))
        b = fifths(e, "low_iv")
        b = b if start is None else b[b.index >= start]
        print(f"Benchmarks (every company with an IV): EW {b.EW.mean() * 100:+.2f}%, "
              f"VW {b.VW.mean() * 100:+.2f}% a month\n")
    if MONEY_NOTES:
        print(f"\nWhat to notice:\n{MONEY_NOTES}")


# ===========================================================================
# STEP 3 - ANYTHING NEW?
# ===========================================================================
def fama_macbeth(e: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Each month: regress the within-sector rank of next month's return on the
    ranks of the signals (all centred at 0.5), keep the slopes."""
    d = e.dropna(subset=cols).reset_index(drop=True)
    r = ranks(d, cols + ["ret_next"]).dropna()
    r["month"] = d.month
    out = {}
    for m, g in r.groupby("month"):
        if len(g) < 50:
            continue
        x = np.column_stack([np.ones(len(g))] + [g[c] - 0.5 for c in cols])
        out[m] = np.linalg.lstsq(x, g.ret_next - 0.5, rcond=None)[0][1:]
    return pd.DataFrame(out, index=cols).T


def anything_new(e: pd.DataFrame) -> None:
    banner("STEP 3 - ANYTHING NEW? TOGETHER WITH LOW VOLATILITY, SUE AND MOMENTUM")
    print("Fama-MacBeth on within-sector ranks: each month next month's return rank\n"
          "on the signal's rank and the controls' ranks; mean slope (NW t). A slope\n"
          "of +0.03 = the top-ranked stock's return rank ~3 points above the bottom's.\n"
          "Company-months with all controls only.\n")
    rows = {}
    for col in IV_SIGNALS:
        for label, cols in [("alone", [col]), ("with controls", [col] + CONTROLS)]:
            s = fama_macbeth(e, cols)
            late = s[s.index >= CLEAN_FROM]
            rows[(col, label)] = {"slope": s[col].mean(), "NW t": t_stat(s[col]),
                                  "2023+": late[col].mean(), "2023+ t": t_stat(late[col]), "months": len(s)}
    t = pd.DataFrame(rows).T
    t.index.names = ["signal", "regression"]
    print(t.to_string(formatters={"slope": "{:+.3f}".format, "NW t": "{:+.1f}".format,
                                  "2023+": "{:+.3f}".format, "2023+ t": "{:+.1f}".format, "months": "{:.0f}".format}))
    s = fama_macbeth(e, IV_SIGNALS + CONTROLS)
    print("\nAll together (every IV signal + the controls):")
    print("  " + "  ".join(f"{c} {s[c].mean():+.3f} ({t_stat(s[c]):+.1f})" for c in IV_SIGNALS + CONTROLS))
    if NEW_NOTES:
        print(f"\nWhat to notice:\n{NEW_NOTES}")


def main() -> None:
    e = load()
    predict(e)
    money(e)
    anything_new(e)
    print("\nDONE.")


if __name__ == "__main__":
    main()
