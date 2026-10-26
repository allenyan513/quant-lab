"""
tone_signal.py  (P12.2b - does the change in tone predict returns?)
====================================================================
No downloads: reads tone.py's scores, P6's cached daily prices and monthly
panel, P10's announcements and monthly signals.

    python tone_signal.py

    STEP 1  Around the release: daily returns by fifth of tone change, day -1 .. +60
    STEP 2  Onto the monthly panel: the latest release known at month-end
    STEP 3  Does it predict next month? IC by size of company, next to SUE
    STEP 4  How long does it last? IC by the age of the release
    STEP 5  What would it have earned, and does it add to SUE?

The signals (from tone.py; within-company changes, so house style is gone):
    d_tone        tone minus the same company's previous release
    d_tone_resid  the same, minus what SUE and revenue surprise explain
    d_tone_yoy    tone minus the release of the same quarter a year earlier
    tone          the level, for comparison (mostly house style - 12.2a)
Timing, as P10 plus one rule: known from the close of the trading day after
the announcement (P10's EAR window), and never before the trading day after
the 8-K's filing date (5% are filed a day late - 12.1 STEP 3).
"""

from __future__ import annotations

import sys
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p06-data"))
sys.path.insert(0, str(ROOT / "research" / "p08-single-factor"))
sys.path.insert(0, str(ROOT / "research" / "p10-earnings-drift"))
import build_signals as bs  # noqa: E402  (P10: daily price files, return limits)
import single_signal as ss  # noqa: E402  (P10: IC, fifths and costs, universes; sets MIN_GROUP 10)
import single_factor as sf  # noqa: E402  (P8: panel, Newey-West)
import validate  # noqa: E402

OUT = ROOT / "data" / "p12"
P10 = ROOT / "data" / "p10"
SIGNALS = ["d_tone", "d_tone_resid", "d_tone_yoy", "tone"]
REFERENCE = ["SUE"]
MAX_AGE = 120                     # days, as P10
WINDOWS = [(-1, 1), (2, 5), (6, 20), (21, 60)]
AGES = ss.AGES

# What to notice, written AFTER running.
EVENT_NOTES = """\
  * The words move the price at once: the most upbeat change beats the most
    downbeat by +2.7 points over days -1..+1 (t 16), +2.1 after removing what
    SUE and revenue surprise explain. SUE's own gap is +6.9.
  * And then they stop. Among all stocks a little more follows in the first
    four weeks (+0.3 on days +2..+5, +0.3 on +6..+20), nothing after day 20.
    Among $1B+ the first weeks even give some back (-0.1, then -0.3, t -2.3).
  * SUE is different: +1.2 more on days +6..+20 (t 5.8) and +1.1-1.2 on
    days +21..+60. That is P10's drift; tone has none."""
MONTH_NOTES = """\
  * 80% of eligible company-months have a change in tone (94% of $10B+);
    fewer than SUE's 84% because a company needs two releases in a row.
  * Same timing as P10 (Apple's January 29 release is used from February).
    Apple's change of +2.00 that quarter is an example of a big one."""
IC_NOTES = """\
  * The change in tone does not predict next month: IC -0.000 (all), -0.005
    ($10B+), and the version beyond the numbers is 0/6 years above zero.
    Hypothesis 'some drift remains' - rejected. Like P11's rating changes,
    the news is in the price within two days.
  * Two small leftovers, both outside the big companies:
    - change vs A YEAR ago +0.013 (t 3.2), positive 6/6 years, but +0.004
      among $1B+. Possibly seasonal wording cancels out that way; small.
    - the LEVEL of tone is negative, -0.013 (t -3.1): more upbeat, worse next
      month, -0.014 (t -2.6) among $1B+ too. It sits among loss-makers
      (-0.014, t -3.0); among profitable companies it is -0.004 (t -1.0),
      $1B+ included. Upbeat stories from companies that lose money - the
      'tone management' of Huang, Teoh & Zhang (2014), or biotech optimism.
      It is the level, i.e. house style: a trait of the company, not news."""
AGE_NOTES = """\
  * No age works: +0.004 for releases under a month old (all), +0.009 among
    $1B+ - and negative from the second month on (-0.005 to -0.028). If
    anything, a slight give-back, as STEP 1 showed for $1B+."""
MONEY_NOTES = """\
  * Nothing to earn: Q5-Q1 -0.14% a month (all and $1B+), -0.30% among $10B+
    (t -2.8, but the median Q5-Q1 is +0.05 - a few stocks, not a pattern).
    Long-only Q5 after costs trails the universe in every size.
  * Adding it to SUE HURTS: IC +0.026 -> +0.019 (all), +0.023 -> +0.011
    ($10B+), every difference t -2.5 to -3.4; long-only $10B+ +0.45% ->
    +0.13%. Averaging in a signal with no forward information dilutes one
    that has it. SUE stays as it is.
  * 12.2's answer: management's words carry news (STEP 1), the market reads
    them within two days, and nothing is left for a monthly strategy. The
    SUE number drifts; the words do not."""


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def daily() -> tuple[pd.DataFrame, pd.Series]:
    """Daily returns (P10's files and limits) and the equal-weighted market."""
    files = sorted(bs.PRICES.glob("from-2015-01-01_*.json"))
    with ProcessPoolExecutor(max_workers=8) as pool:
        parts = [p for p in pool.map(bs.read_prices, files, chunksize=100) if p is not None]
    d = pd.concat(parts, ignore_index=True)
    d["date"] = pd.to_datetime(d["date"])
    d["adjClose"] = pd.to_numeric(d["adjClose"], errors="coerce").astype(float)
    d = d[d["adjClose"] > 0].drop_duplicates(["symbol", "date"])
    price = d.pivot(index="date", columns="symbol", values="adjClose").sort_index()
    ret = price.pct_change(fill_method=None)
    ret = ret.where((ret > bs.DAY_LOW) & (ret < bs.DAY_HIGH))
    return ret, ret.mean(axis=1)


def load_releases(dates: pd.DatetimeIndex) -> pd.DataFrame:
    t = pd.read_parquet(OUT / "tone.parquet")
    t = t[t["tone"].notna() & t["announced"].notna()].reset_index(drop=True)
    a = pd.read_parquet(P10 / "announcement_signals.parquet", columns=["symbol", "date", "known_after"])
    a = a.rename(columns={"symbol": "ticker", "date": "announced"}).drop_duplicates(["ticker", "announced"])
    t = t.merge(a, on=["ticker", "announced"], how="left")
    d = dates.to_numpy()
    day0 = np.searchsorted(d, t["announced"].to_numpy(), side="left")
    t["day0"] = day0
    filed = np.searchsorted(d, t["filed"].to_numpy(), side="left")      # first trading day on/after filing
    after_filed = pd.Series(d[np.minimum(filed + 1, len(d) - 1)], index=t.index)
    after_day0 = pd.Series(d[np.minimum(day0 + 1, len(d) - 1)], index=t.index)
    t["known_after"] = pd.concat([t["known_after"].fillna(after_day0), after_day0, after_filed],
                                 axis=1).max(axis=1)
    # Size when it was filed, for the $1B+ split.
    p = pd.read_parquet(sf.PANEL, columns=["cik", "month", "mcap"]).drop_duplicates(["cik", "month"])
    t["month"] = t["filed"].dt.to_period("M")
    return t.merge(p, on=["cik", "month"], how="left").drop(columns=["month"])


# ===========================================================================
# STEP 1 - AROUND THE RELEASE
# ===========================================================================
def event_study(t: pd.DataFrame, ret: pd.DataFrame, market: pd.Series) -> None:
    banner("STEP 1 - AROUND THE RELEASE: DAILY RETURNS BY FIFTH OF TONE CHANGE, DAY -1 .. +60")
    col = ret.columns.get_indexer(t["ticker"])
    lo, hi = WINDOWS[0][0], WINDOWS[-1][1]
    ok = (col >= 0) & (t["day0"] + lo >= 0) & (t["day0"] + hi < len(ret))
    e = t[ok].reset_index(drop=True)
    c, d0 = col[ok], e["day0"].to_numpy()
    R, M = ret.to_numpy(), market.to_numpy()
    for a, b in WINDOWS:
        # Cumulative abnormal return: the sum of (stock - market) over the days.
        ab = np.stack([R[d0 + k, c] - M[d0 + k] for k in range(a, b + 1)], axis=1)
        e[f"{a:+d}..{b:+d}"] = np.where(np.isnan(ab).all(axis=1), np.nan, np.nansum(ab, axis=1))
    cols = [f"{a:+d}..{b:+d}" for a, b in WINDOWS]
    e["quarter"] = e["announced"].dt.to_period("Q")
    print(f"Releases with daily prices from day {lo} to +{hi}: {len(e):,} of {len(t):,}\n")
    print("Cumulative abnormal return (stock minus the equal-weighted market), % , for\n"
          "the fifth with the most positive change and the most negative; fifths formed\n"
          "within each calendar quarter. t: from the quarter-by-quarter Q5-Q1 (Newey-West).\n")
    rows = {}
    for name, part in (("all", e), ("$1B+", e[e["mcap"] >= 1e9])):
        for s in ["d_tone", "d_tone_resid"] + REFERENCE:
            x = part[part[s].notna()]
            q = np.ceil(x.groupby("quarter")[s].rank(pct=True) * 5)
            for w in cols:
                by = x.groupby([x["quarter"], q])[w].mean().unstack()
                diff = by[5.0] - by[1.0]
                rows[(name, s, w)] = {"Q1": x.loc[q == 1, w].mean(), "Q5": x.loc[q == 5, w].mean(),
                                      "Q5-Q1": diff.mean(), "t": diff.mean() / sf.newey_west_se(diff, 2)}
    out = pd.DataFrame(rows).T
    out.index.names = ["releases", "signal", "days"]
    pct = lambda v: f"{100 * v:+.2f}"
    print(out.to_string(formatters={"Q1": pct, "Q5": pct, "Q5-Q1": pct, "t": "{:+.1f}".format}))
    if EVENT_NOTES:
        print(f"\nWhat to notice:\n{EVENT_NOTES}")


# ===========================================================================
# STEP 2 - ONTO THE MONTHLY PANEL
# ===========================================================================
def monthly(t: pd.DataFrame, dates: pd.DatetimeIndex) -> pd.DataFrame:
    banner("STEP 2 - ONTO THE MONTHLY PANEL: THE LATEST RELEASE KNOWN AT MONTH-END")
    e = ss.load()
    last_day = pd.Series(dates, index=dates).groupby(dates.to_period("M")).max()
    e["last_day"] = e["month"].map(last_day)
    e = e.dropna(subset=["last_day"])
    sig = t[["cik", "announced", "known_after"] + SIGNALS].sort_values("known_after")
    # Strictly before the month's last trading day, as P10.
    m = pd.merge_asof(e.sort_values("last_day"), sig, left_on="last_day", right_on="known_after",
                      by="cik", direction="backward", allow_exact_matches=False)
    m["tone_age"] = (m["last_day"] - m["announced"]).dt.days
    m.loc[m["tone_age"] > MAX_AGE, SIGNALS] = np.nan
    print(f"Eligible company-months {m['month'].min()} .. {m['month'].max()} with each signal "
          f"(release at most {MAX_AGE} days old):\n")
    have = m.groupby("size_group", observed=True)[SIGNALS + REFERENCE].apply(lambda g: g.notna().mean())
    have.loc["all eligible"] = m[SIGNALS + REFERENCE].notna().mean()
    print(have.to_string(float_format=lambda v: f"{v:.0%}"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = pd.Series({k: g["d_tone"].corr(g["SUE"], method="spearman") for k, g in m.groupby("month")})
    print(f"\nMonthly rank correlation of d_tone with SUE: mean {c.mean():+.3f}")
    ex = m[(m["ticker"] == "AAPL") & m["month"].between(pd.Period("2025-12", "M"), pd.Period("2026-08", "M"))]
    print("\nApple, month by month:\n")
    print(ex[["month", "last_day", "announced", "tone_age", "tone", "d_tone", "SUE"]].to_string(
        index=False, formatters={"last_day": "{:%Y-%m-%d}".format, "announced": "{:%Y-%m-%d}".format,
                                 "tone": "{:+.2f}".format, "d_tone": "{:+.2f}".format, "SUE": "{:+.3%}".format}))
    if MONTH_NOTES:
        print(f"\nWhat to notice:\n{MONTH_NOTES}")
    return m


# ===========================================================================
# STEP 3 - DOES IT PREDICT NEXT MONTH?
# ===========================================================================
def predict(e: pd.DataFrame) -> None:
    banner("STEP 3 - DOES IT PREDICT NEXT MONTH? IC BY SIZE OF COMPANY, NEXT TO SUE")
    rows = {}
    for name, pick in ss.UNIVERSES.items():
        u = pick(e)
        for col in SIGNALS + REFERENCE:
            ic = ss.ic_series(u, col)
            rows[(col, name)] = f"{ic.mean():+.3f} ({ic.mean() / sf.newey_west_se(ic, 3):+.1f})"
    print(f"Mean monthly within-sector IC with next month's return, {e['month'].min()} .. "
          f"{e['month'].max()}\n(Newey-West t). Each universe ranked on its own.\n")
    print(pd.Series(rows).unstack()[list(ss.UNIVERSES)].loc[SIGNALS + REFERENCE].to_string())
    rows = {}
    for col in SIGNALS + REFERENCE:
        ic = ss.ic_series(e, col)
        by = ic.groupby(ic.index.year).mean()
        big = ss.ic_series(e[e["mcap"] >= 1e9], col)
        rows[col] = {**{str(y): v for y, v in by.items()}, "years > 0": f"{(by > 0).sum()}/{len(by)}",
                     "2023+": ic[ic.index >= sf.CLEAN_FROM].mean(),
                     "$1B+, 2023+": big[big.index >= sf.CLEAN_FROM].mean()}
    out = pd.DataFrame(rows).T
    print("\nBy year (all eligible), and 2023 on:\n")
    print(out.to_string(formatters={c: (lambda v: f"{v:+.3f}") for c in out.columns if c != "years > 0"}))
    # 12.2a: loss-makers write more upbeat releases. Is the level's sign theirs?
    rows = {}
    for name, u in (("profitable", e[e["profitable"] == 1]), ("loss-making", e[e["profitable"] == 0]),
                    ("$1B+ profitable", e[(e["mcap"] >= 1e9) & (e["profitable"] == 1)])):
        for col in ("tone", "d_tone_yoy"):
            ic = ss.ic_series(u, col)
            rows[(col, name)] = f"{ic.mean():+.3f} ({ic.mean() / sf.newey_west_se(ic, 3):+.1f})"
    print("\nThe two signals with a t above 2, split by P6's 'profitable':\n")
    print(pd.Series(rows).unstack().to_string())
    if IC_NOTES:
        print(f"\nWhat to notice:\n{IC_NOTES}")


# ===========================================================================
# STEP 4 - HOW LONG DOES IT LAST?
# ===========================================================================
def drift(e: pd.DataFrame) -> None:
    banner("STEP 4 - HOW LONG DOES IT LAST? IC BY THE AGE OF THE RELEASE")
    rows = {}
    for name in ("all eligible", "$1B+"):
        u = ss.UNIVERSES[name](e)
        for lo, hi in AGES:
            part = u[u["tone_age"].between(lo, hi)]
            key = (name, f"{lo}-{hi} days")
            rows[key] = {col: ss.ic_series(part, col, keys=["month"]).mean()
                         for col in ["d_tone", "d_tone_resid"]}
            rows[key]["stocks / month"] = part[part["d_tone"].notna()].groupby("month").size().mean()
    out = pd.DataFrame(rows).T
    out.index.names = ["universe", "released"]
    print("Company-months split by the age of the last release at month-end; IC with\n"
          "next month's return within each group, ranked within the month.\n")
    print(out.to_string(formatters={"d_tone": "{:+.3f}".format, "d_tone_resid": "{:+.3f}".format,
                                    "stocks / month": "{:,.0f}".format}))
    if AGE_NOTES:
        print(f"\nWhat to notice:\n{AGE_NOTES}")


# ===========================================================================
# STEP 5 - WHAT WOULD IT HAVE EARNED, AND DOES IT ADD TO SUE?
# ===========================================================================
def money(e: pd.DataFrame) -> None:
    banner("STEP 5 - WHAT WOULD IT HAVE EARNED, AND DOES IT ADD TO SUE?")
    rows = {}
    for name in ("all eligible", "$1B+", "$10B+"):
        u = ss.UNIVERSES[name](e)
        for col in ["d_tone", "d_tone_resid"] + REFERENCE:
            rows[(name, col)] = ss.fifths_money(u, col)
    out = pd.DataFrame(rows).T
    out.index.names = ["universe", "signal"]
    pct = lambda v: f"{v * 100:+.2f}"
    print("Sector-neutral fifths, equal-weighted, rebalanced monthly; % a month. As P10.3:\n"
          "net = Q5-Q1 after costs and borrow fee; 'Q5 net vs all' = long-only Q5 after\n"
          "costs minus the universe's average.\n")
    print(out.to_string(formatters={"Q5-Q1": pct, "NW t": "{:+.1f}".format, "median Q5-Q1": pct,
                                    "long leg": pct, "short leg": pct, "turnover": "{:.0%}".format,
                                    "net": pct, "Q5 net vs all": pct, "Q5 vs all t": "{:+.1f}".format}))

    # SUE + tone: the average of the two within-sector ranks (tone missing ->
    # SUE alone). Equal weights, fixed before looking.
    print("\nSUE alone vs SUE + change in tone (average of the two within-sector ranks):\n")
    rows = {}
    for name in ("all eligible", "$1B+", "$10B+"):
        u = ss.UNIVERSES[name](e)
        u = u[u["SUE"].notna()].reset_index(drop=True)
        keys = [u["month"], u["sector"]]
        r = validate.sector_rank(u[["SUE", "d_tone_resid"]], keys)
        u["SUE + tone"] = r.mean(axis=1)                     # mean skips a missing tone
        a, b = ss.ic_series(u, "SUE"), ss.ic_series(u, "SUE + tone")
        diff = (b - a).dropna()
        f_a, f_b = ss.fifths_money(u, "SUE"), ss.fifths_money(u, "SUE + tone")
        rows[name] = {"IC SUE": a.mean(), "IC SUE + tone": b.mean(), "gain": diff.mean(),
                      "gain t": diff.mean() / sf.newey_west_se(diff, 3),
                      "Q5 net vs all, SUE": f_a["Q5 net vs all"], "Q5 net vs all, SUE + tone": f_b["Q5 net vs all"],
                      "t (SUE + tone)": f_b["Q5 vs all t"]}
    out = pd.DataFrame(rows).T
    print(out.to_string(formatters={"IC SUE": "{:+.3f}".format, "IC SUE + tone": "{:+.3f}".format,
                                    "gain": "{:+.4f}".format, "gain t": "{:+.1f}".format,
                                    "Q5 net vs all, SUE": pct, "Q5 net vs all, SUE + tone": pct,
                                    "t (SUE + tone)": "{:+.1f}".format}))
    if MONEY_NOTES:
        print(f"\nWhat to notice:\n{MONEY_NOTES}")


def main() -> None:
    ret, market = daily()
    t = load_releases(ret.index)
    event_study(t, ret, market)
    e = monthly(t, ret.index)
    predict(e)
    drift(e)
    money(e)


if __name__ == "__main__":
    main()
