"""
report_card.py  (P11.3 - the report card of the analyst rating signals)
========================================================================
No API calls: reads the monthly signals and events of rating_signals.py,
and through P10 and P8 the monthly panel, SUE and the 18 factors.

    python report_card.py

    STEP 1  Do they predict? IC by size of company, next to SUE and the best
            old factor
    STEP 2  How fast does it fade? IC by the age of the change, and the event
            study again by company size, out to day +60
    STEP 3  What would they have earned? Upgraded vs downgraded stocks;
            long-only

Measured exactly as P8 and P10 measured their signals: each month, rank the
signal and next month's return within (month, sector), correlate the ranks.

Only the rating-change counts: the monthly consensus counts are frozen for
most of 2021-2024 (check_grades STEP 5).
"""

from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p10-earnings-drift"))
import build_signals as bs  # noqa: E402  (P10: daily prices, returns, the market)
import single_signal as ss  # noqa: E402  (P10: load, IC, fifths; through it P8's sf)

sf = ss.sf
OUT = ROOT / "data" / "p11"
SIGNALS = ["net_30", "net_90", "net_away_90"]
COMPARE = ["SUE", "return_on_capital"]
NETS = SIGNALS
SIZES = {"under $1B": (0, 1e9), "$1-10B": (1e9, 1e10), "$10B+": (1e10, np.inf)}
SPANS = {"day 0": (0, 0), "day +1": (1, 1), "+2..+5": (2, 5), "+6..+20": (6, 20), "+21..+60": (21, 60)}

# What to notice, written AFTER running.
IC_NOTES = """\
  * Tiny: net_30 +0.004 among all stocks (t 2.7), +0.008 among $10B+ (t
    1.5) - a sixth of SUE's IC or less. The ~90% of stocks with no change
    share one rank and dilute it.
  * Among the stocks that HAD a change, net_30 is real: +0.024 (t 3.0). But
    it fades with size like P8's old factors - +0.013 at $1B+, +0.003 at
    $10B+ - the opposite of SUE.
  * It lived in 2021: +0.012 (net_90 +0.019), then ~0 - 2023 on, +0.002
    among all and among $1B+.
  * net_away_90 (changes not right after earnings) is the weakest: the part
    that is not SUE in disguise carries the least."""
FADE_NOTES = """\
  * What there is sits in fresh changes: 0-30 days +0.004 to +0.008, 61-90
    days ~0.
  * The event study by size explains it. Small companies (under $1B) do
    drift: +0.6 (+2..+5), +1.4 (+6..+20), +0.3 points (+21..+60) - the
    classic finding (Womack 1996). From $1B up there is none: -0.1 to +0.2,
    noise. Where many analysts watch, the day-0 jump (+4.2% at $10B+ vs
    +15% for small) is the whole reaction.
  * So the drift survives only where trading is costly and the long-only
    $1B+ plan does not go."""
MONEY_NOTES = """\
  * Upgraded minus downgraded: +0.39% a month at best (net_30, all stocks,
    t 1.5); +0.19 at $1B+, ~0 at $10B+. Nothing significant.
  * Both groups beat the universe average (net_90, all stocks: up +0.33,
    down +0.10). Having any rating change marks a bigger, watched company -
    so 'up net vs all' (+0.18, t 1.4) is partly that, not the direction:
    the downgraded beat the average too. (Before P6's mcap fix: up +0.49,
    down +0.22, up net vs all +0.35 with t 2.3 - it looked like a strategy.)
  * net_30 changes 85% of its upgraded group every month - any edge would
    go to costs.
  * Verdict: as a month-end signal, analyst up/downgrades do not work in
    2021-2026 among $1B+ companies. 11.4 (does it add to SUE?) and 11.5
    (long-only) were skipped: no tradable signal to test."""


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def load() -> pd.DataFrame:
    e = ss.load()
    s = pd.read_parquet(OUT / "signals_monthly.parquet").drop(columns=["ticker"])
    e = e.merge(s, on=["symbol", "month"], how="left")
    # The change's age: net_30 = changes 0-30 days old, then 31-60, 61-90.
    e["net_31_60"] = e["net_60"] - e["net_30"]
    e["net_61_90"] = e["net_90"] - e["net_60"]
    return e


# ===========================================================================
# STEP 1 - DO THEY PREDICT?
# ===========================================================================
def predict(e: pd.DataFrame) -> None:
    banner("STEP 1 - DO THEY PREDICT? IC BY SIZE OF COMPANY, NEXT TO SUE AND THE BEST OLD FACTOR")
    rows = {}
    for name, pick in ss.UNIVERSES.items():
        u = pick(e)
        for col in SIGNALS + COMPARE:
            ic = ss.ic_series(u, col)
            rows[(col, name)] = f"{ic.mean():+.3f} ({ic.mean() / sf.newey_west_se(ic, 3):+.1f})"
    t = pd.Series(rows).unstack()[list(ss.UNIVERSES)].loc[SIGNALS + COMPARE]
    print("Mean monthly within-sector IC with next month's return, 2021-01 .. 2026-08\n"
          "(Newey-West t). The net counts are 0 for most stocks; tied stocks share a\n"
          "rank. Last two rows for scale: SUE (P10) and return on capital (P8).\n")
    print(t.to_string())
    # Among stocks that HAD a change: does more up beat more down? Ranked
    # within the month only - too few changed stocks per sector.
    rows = {}
    for name in ("all eligible", "$1B+", "$10B+"):
        u = ss.UNIVERSES[name](e)
        for col in NETS:
            part = u[u[col] != 0]
            ic = ss.ic_series(part, col, keys=["month"])
            rows[(name, col)] = {"IC": ic.mean(), "NW t": ic.mean() / sf.newey_west_se(ic, 3),
                                 "stocks / month": part.groupby("month").size().mean()}
    t = pd.DataFrame(rows).T
    print("\nOnly the stocks with at least one up/downgrade in the window (ranked\n"
          "within the month):\n")
    print(t.to_string(formatters={"IC": "{:+.3f}".format, "NW t": "{:+.1f}".format,
                                  "stocks / month": "{:,.0f}".format}))
    rows = {}
    for col in SIGNALS + COMPARE:
        ic = ss.ic_series(e, col)
        by = ic.groupby(ic.index.year).mean()
        big = ss.ic_series(e[e["mcap"] >= 1e9], col)
        rows[col] = {**{str(y): v for y, v in by.items()}, "years > 0": f"{(by > 0).sum()}/{len(by)}",
                     "2023+": ic[ic.index >= ss.CLEAN_FROM].mean(),
                     "$1B+, 2023+": big[big.index >= ss.CLEAN_FROM].mean()}
    t = pd.DataFrame(rows).T
    print("\nBy year (all eligible), and 2023 on:\n")
    print(t.to_string(formatters={c: (lambda v: f"{v:+.3f}") for c in t.columns if c != "years > 0"}))
    if IC_NOTES:
        print(f"\nWhat to notice:\n{IC_NOTES}")


# ===========================================================================
# STEP 2 - HOW FAST DOES IT FADE?
# ===========================================================================
def event_windows(e: pd.DataFrame) -> pd.DataFrame:
    """Cumulative abnormal return per event over each span, with the
    company's size at the end of the month before."""
    with contextlib.redirect_stdout(io.StringIO()):     # P10 already printed its STEP 1
        price, ret, market = bs.daily()
    g = pd.read_parquet(OUT / "rating_events.parquet")
    dates = price.index.to_numpy()
    day0 = np.searchsorted(dates, g["date"].to_numpy(), side="left")
    ok = day0 + 60 < len(dates)
    g, day0 = g[ok].reset_index(drop=True), day0[ok]
    col = price.columns.get_indexer(g["symbol"])
    R, M = ret.to_numpy(), market.to_numpy()
    for name, (lo, hi) in SPANS.items():
        g[name] = np.nansum(np.stack([R[day0 + k, col] - M[day0 + k] for k in range(lo, hi + 1)], axis=1), axis=1)
    size = e[["ticker", "month", "mcap"]].assign(month=e["month"] + 1)   # last month's size
    g["month"] = g["date"].dt.to_period("M")
    g = g.merge(size, left_on=["symbol", "month"], right_on=["ticker", "month"], how="inner")
    return g


def fade(e: pd.DataFrame) -> None:
    banner("STEP 2 - HOW FAST DOES IT FADE? IC BY THE AGE OF THE CHANGE; EVENTS BY SIZE")
    rows = {}
    for name in ("all eligible", "$1B+", "$10B+"):
        u = ss.UNIVERSES[name](e)
        for col, label in (("net_30", "0-30 days"), ("net_31_60", "31-60 days"), ("net_61_90", "61-90 days")):
            ic = ss.ic_series(u, col)
            rows[(name, label)] = {"IC": ic.mean(), "NW t": ic.mean() / sf.newey_west_se(ic, 3),
                                   "with a change": u[col].ne(0).mean()}
    t = pd.DataFrame(rows).T
    t.index.names = ["universe", "changes made"]
    print("Net up/downgrades counted only over one slice of the past: 0-30, 31-60 or\n"
          "61-90 days before the month's end. Within-sector IC with next month's\n"
          "return:\n")
    print(t.to_string(formatters={"IC": "{:+.3f}".format, "NW t": "{:+.1f}".format,
                                  "with a change": "{:.0%}".format}))

    g = event_windows(e)
    g = g[g["date"] >= "2021-01-01"]
    rows = {}
    for name, (lo, hi) in SIZES.items():
        part = g[(g["mcap"] >= lo) & (g["mcap"] < hi)]
        up, down = part[part["direction"] > 0], part[part["direction"] < 0]
        rows[name] = {**{k: up[k].mean() - down[k].mean() for k in SPANS}, "events": len(part)}
    t = pd.DataFrame(rows).T
    print("\nThe event study again (P11.2 STEP 3), 2021 on, by the company's size at\n"
          "the end of the month before: cumulative abnormal return of upgrades minus\n"
          "downgrades over each span, out to day +60.\n")
    print(t.to_string(formatters={**{k: "{:+.2%}".format for k in SPANS}, "events": "{:,.0f}".format}))
    if FADE_NOTES:
        print(f"\nWhat to notice:\n{FADE_NOTES}")


# ===========================================================================
# STEP 3 - WHAT WOULD THEY HAVE EARNED?
# ===========================================================================
def groups_money(u: pd.DataFrame, col: str) -> dict:
    """Three groups, not fifths (80% are tied at 0, P8's ties problem):
    upgraded (net > 0), unchanged, downgraded (net < 0); equal-weighted,
    rebalanced monthly."""
    d = u[u["ret_next"].notna()].reset_index(drop=True)
    side = np.sign(d[col].fillna(0))
    by = d.groupby(["month", side])["ret_next"].mean().unstack()
    by["all"] = d.groupby("month")["ret_next"].mean()
    long = sf.leg_trading(d, side == 1)
    ud = (by[1] - by[-1]).loc[long.index]
    lo = (by[1] - by["all"]).loc[long.index] - long["cost"]
    return {"up stocks": (side == 1).groupby(d["month"]).sum().mean(),
            "down stocks": (side == -1).groupby(d["month"]).sum().mean(),
            "up - down": ud.mean(), "NW t": ud.mean() / sf.newey_west_se(ud, 3),
            "up vs all": (by[1] - by["all"]).mean(), "down vs all": (by[-1] - by["all"]).mean(),
            "up turnover": long["turnover"].mean(),
            "up net vs all": lo.mean(), "net t": lo.mean() / sf.newey_west_se(lo, 3)}


def money(e: pd.DataFrame) -> None:
    banner("STEP 3 - WHAT WOULD THEY HAVE EARNED? UPGRADED VS DOWNGRADED; LONG-ONLY")
    pct = lambda v: f"{v * 100:+.2f}"
    rows = {}
    for name in ("all eligible", "$1B+", "$10B+"):
        u = ss.UNIVERSES[name](e)
        for col in NETS:
            rows[(name, col)] = groups_money(u, col)
    t = pd.DataFrame(rows).T
    t.index.names = ["universe", "signal"]
    print("Stocks with net upgrades in the window vs net downgrades, equal-weighted,\n"
          "rebalanced monthly, 2021-02 .. 2026-09, % a month. 'up net vs all': the\n"
          "upgraded group after P5's costs minus the universe's average (long-only).\n")
    print(t.to_string(formatters={"up stocks": "{:,.0f}".format, "down stocks": "{:,.0f}".format,
                                  "up - down": pct, "NW t": "{:+.1f}".format, "up vs all": pct,
                                  "down vs all": pct, "up turnover": "{:.0%}".format,
                                  "up net vs all": pct, "net t": "{:+.1f}".format}))
    if MONEY_NOTES:
        print(f"\nWhat to notice:\n{MONEY_NOTES}")


def main() -> None:
    e = load()
    predict(e)
    fade(e)
    money(e)


if __name__ == "__main__":
    main()
