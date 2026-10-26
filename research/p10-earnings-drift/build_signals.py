"""
build_signals.py  (P10.2 - three earnings signals, point in time)
==================================================================
No API calls: reads the announcements check_earnings.py saved, P6's cached
daily prices and P6's monthly panel.

    python build_signals.py

    STEP 1  Daily returns, and 'the market' to compare them with
    STEP 2  One row per announcement: the three signals
    STEP 3  Are the dates right? An event study around each announcement
    STEP 4  Onto the monthly panel: the latest announcement known at month-end

The three signals, for each announcement on day 0:
    SUE      (actual EPS - estimated EPS) / share price before day -1
             - how far earnings beat the analysts, per dollar of share
    revenue  actual revenue / estimated revenue - 1 (beyond +-50% = missing,
             a mismatch of definitions - 10.1 STEP 5)
    EAR      the stock's return minus the market's over days -1, 0, +1 -
             how the market itself graded the news (no analysts needed)
FMP's EPS and our adjusted prices are both split-adjusted (Nvidia's 2024
EPS is per post-split share), so the ratio is consistent.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import check_earnings  # noqa: E402  (MAX_REVENUE_SURPRISE)

PRICES = ROOT / "data" / "fmp_cache" / "historical-price-eod__dividend-adjusted"
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
OUT = ROOT / "data" / "p10"
FIRST_DAY = "2019-12-01"
DAY_LOW, DAY_HIGH = -0.9, 3.0     # P7's rule: a daily return outside is a data error
EVENT_DAYS = range(-5, 6)
MAX_AGE = 120                     # days: an older announcement is stale (the next is overdue)

# What to notice, written AFTER running.
DAILY_NOTES = (
    "  -> ~5,100 stocks a day. The equal-weighted market averages +0.13% a day:\n"
    "     a typical stock's return is skewed (a few huge winners), so the\n"
    "     EW average sits above the median stock. Abnormal returns are\n"
    "     measured against it, so a typical stock's EAR is slightly negative."
)
SIGNAL_NOTES = (
    "  -> The three signals agree only loosely (rank correlations ~0.2): a\n"
    "     beat does not guarantee a rise. Apple, July 2026: EPS beat (+0.04%\n"
    "     of the price), revenue in line, and the stock fell 8.5% against the\n"
    "     market - the market read something else (guidance, margins) that\n"
    "     the EPS number does not hold. EAR captures that; SUE cannot.\n"
    "  -> SUE is tiny for big companies (Apple +0.02 to +0.07% of its price)\n"
    "     and huge at the tails (5%: -7.9%, small loss-makers missing badly).\n"
    "     Only its RANK within a month will be used, so the scale does not\n"
    "     matter.\n"
    "  -> Coverage: EAR 94% (it only needs prices), SUE 80% (needs an\n"
    "     estimate), revenue 66% (estimates missing or definitions clash)."
)
EVENT_NOTES = (
    "  -> The dates are right. Almost the whole reaction sits on day 0\n"
    "     (+2.3 points between the fifths) and day +1 (+3.8): day +1 is the\n"
    "     larger because most companies release after the close. From day +2\n"
    "     the gap is 0.1-0.2 points a day; a batch of early-by-one-day dates\n"
    "     would have put a reaction there.\n"
    "  -> That is the check 10.1 could not do: a wrong EARLY date - the\n"
    "     dangerous kind - would move the reaction later. It did not.\n"
    "  -> Days +2 to +5 still lean the same way (+0.1 to +0.24 a day): the\n"
    "     first sign of DRIFT - the market keeps moving in the surprise's\n"
    "     direction after the news is out. 10.3 measures it at monthly scale.\n"
    "  -> Days -5 to -1 lean slightly too (+0.06 to +0.16): some news leaks\n"
    "     or is anticipated before the release."
)
MONTH_NOTES = (
    "  -> 84% of eligible company-months have a SUE, 96% an EAR; for $10B+\n"
    "     companies 99-100%.\n"
    "  -> The signal ages: at month-end the last announcement is a median 51\n"
    "     days old; a third are under a month old. 10.3 checks whether fresh\n"
    "     surprises predict better than old ones.\n"
    "  -> Apple shows the strict timing: the January 29 release (EAR window\n"
    "     closing on the 30th, the month's last trading day) is NOT used for\n"
    "     January - January still uses October's release; February uses it."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ===========================================================================
# STEP 1 - DAILY RETURNS AND THE MARKET
# ===========================================================================
def read_prices(path: Path) -> pd.DataFrame | None:
    rows = json.loads(path.read_text())["data"] or []
    d = pd.DataFrame([r for r in rows if r.get("date", "") >= FIRST_DAY], columns=["symbol", "date", "adjClose"])
    return d if len(d) else None


def daily() -> tuple[pd.DataFrame, pd.DataFrame, pd.Series]:
    banner("STEP 1 - DAILY RETURNS, AND 'THE MARKET' TO COMPARE THEM WITH")
    files = sorted(PRICES.glob("from-2015-01-01_*.json"))
    with ProcessPoolExecutor(max_workers=8) as pool:
        parts = [p for p in pool.map(read_prices, files, chunksize=100) if p is not None]
    d = pd.concat(parts, ignore_index=True)
    d["date"] = pd.to_datetime(d["date"])
    d["adjClose"] = pd.to_numeric(d["adjClose"], errors="coerce").astype(float)
    d = d[d["adjClose"] > 0].drop_duplicates(["symbol", "date"])
    price = d.pivot(index="date", columns="symbol", values="adjClose").sort_index()
    ret = price.pct_change(fill_method=None)
    ret = ret.where((ret > DAY_LOW) & (ret < DAY_HIGH))
    # The market: every stock's return that day, equally weighted. Our
    # universe has no index funds (P6 kept common stocks only), so this is
    # the market a typical stock lives in.
    market = ret.mean(axis=1)
    print(f"Symbols with daily prices: {price.shape[1]:,}; trading days {price.index.min():%Y-%m-%d} .. "
          f"{price.index.max():%Y-%m-%d} ({len(price):,}); daily returns: {ret.notna().sum().sum():,}")
    print(f"Market (equal-weighted) daily return: mean {market.mean():+.3%}, std {market.std():.2%}; "
          f"stocks per day ~{ret.notna().sum(axis=1).median():,.0f}")
    if DAILY_NOTES:
        print(f"\nWhat to notice:\n{DAILY_NOTES}")
    return price, ret, market


# ===========================================================================
# STEP 2 - ONE ROW PER ANNOUNCEMENT
# ===========================================================================
def per_announcement(price: pd.DataFrame, ret: pd.DataFrame, market: pd.Series) -> tuple[pd.DataFrame, np.ndarray]:
    banner("STEP 2 - ONE ROW PER ANNOUNCEMENT: THE THREE SIGNALS")
    a = pd.read_parquet(OUT / "announcements.parquet")
    a = a[(a["date"] >= "2020-01-01") & a["symbol"].isin(price.columns)].reset_index(drop=True)
    dates = price.index.to_numpy()
    # Day 0 = the first trading day on or after the announcement date (a
    # Saturday release is traded on Monday).
    day0 = np.searchsorted(dates, a["date"].to_numpy(), side="left")
    ok = (day0 >= 6) & (day0 + 5 < len(dates))
    a, day0 = a[ok].reset_index(drop=True), day0[ok]
    col = price.columns.get_indexer(a["symbol"])
    R, P, M = ret.to_numpy(), price.to_numpy(), market.to_numpy()
    # Abnormal return on each day from -5 to +5: the stock minus the market.
    ab = np.stack([R[day0 + k, col] - M[day0 + k] for k in EVENT_DAYS], axis=1)
    window = [day0 - 1, day0, day0 + 1]
    stock3 = np.prod([1 + R[w, col] for w in window], axis=0)
    market3 = np.prod([1 + M[w] for w in window], axis=0)
    a["EAR"] = stock3 - market3
    a["price_before"] = P[day0 - 2, col]                # the close before the window opens
    a["SUE"] = (a["epsActual"] - a["epsEstimated"]) / a["price_before"]
    rev = a["revenueActual"] / a["revenueEstimated"].where(a["revenueEstimated"] > 0) - 1
    a["revenue"] = rev.where(rev.abs() <= check_earnings.MAX_REVENUE_SURPRISE)
    # Usable from the close of day +1, when the EAR window has closed.
    a["known_after"] = dates[day0 + 1]
    print(f"Announcements 2020-01 .. with daily prices around them: {len(a):,}\n")
    have = a[["SUE", "revenue", "EAR"]].notna().mean()
    print("Share with each signal: " + ", ".join(f"{k} {v:.0%}" for k, v in have.items()))
    q = a[["SUE", "revenue", "EAR"]].quantile([0.05, 0.25, 0.5, 0.75, 0.95]).T
    print("\nPercentiles (SUE: surprise per $1 of share price; revenue and EAR: returns):\n")
    print(q.to_string(float_format=lambda v: f"{v:+.2%}"))
    c = a[["SUE", "revenue", "EAR"]].corr(method="spearman")
    print("\nRank correlation between the three:\n")
    print(c.to_string(float_format=lambda v: f"{v:+.2f}"))
    ex = a[(a["symbol"].isin(["AAPL", "NVDA"])) & (a["date"] >= "2026-01-01")]
    print("\nExamples:\n")
    print(ex[["symbol", "date", "epsActual", "epsEstimated", "price_before", "SUE", "revenue", "EAR",
              "known_after"]].to_string(index=False, formatters={
                  "date": "{:%Y-%m-%d}".format, "known_after": "{:%Y-%m-%d}".format,
                  "epsActual": "{:.2f}".format, "epsEstimated": "{:.2f}".format,
                  "price_before": "{:.2f}".format, "SUE": "{:+.3%}".format, "revenue": "{:+.1%}".format,
                  "EAR": "{:+.1%}".format}))
    if SIGNAL_NOTES:
        print(f"\nWhat to notice:\n{SIGNAL_NOTES}")
    return a, ab


# ===========================================================================
# STEP 3 - ARE THE DATES RIGHT?
# ===========================================================================
def event_study(a: pd.DataFrame, ab: np.ndarray) -> None:
    banner("STEP 3 - ARE THE DATES RIGHT? AN EVENT STUDY AROUND EACH ANNOUNCEMENT")
    s = a["SUE"].to_numpy()
    have = ~np.isnan(s)
    # Fifths of SUE within each calendar quarter (surprises differ by season).
    q = a.loc[have].groupby(a.loc[have, "date"].dt.to_period("Q"))["SUE"].transform(
        lambda x: np.ceil(x.rank(pct=True) * 5)).to_numpy()
    abh = ab[have]
    rows = {}
    for k_i, k in enumerate(EVENT_DAYS):
        x = abh[:, k_i]
        ok = ~np.isnan(x)
        rows[k] = {"top fifth (beat most)": np.nanmean(x[q == 5]), "bottom fifth (missed most)": np.nanmean(x[q == 1]),
                   "difference": np.nanmean(x[q == 5]) - np.nanmean(x[q == 1]),
                   "corr(SUE, abnormal return)": pd.Series(s[have][ok]).corr(pd.Series(x[ok]), method="spearman")}
    t = pd.DataFrame(rows).T
    t.index.name = "day"
    print("Average abnormal return (stock minus market) on each day around the\n"
          "announcement, for the fifth of announcements that beat the estimate most\n"
          "and the fifth that missed most. If FMP's dates are right, the reaction\n"
          "sits on day 0 (released before or during trading) and day +1 (released\n"
          "after the close). If many dates were EARLY, it would show up on +2, +3...\n")
    print(t.to_string(formatters={"top fifth (beat most)": "{:+.2%}".format,
                                  "bottom fifth (missed most)": "{:+.2%}".format,
                                  "difference": "{:+.2%}".format,
                                  "corr(SUE, abnormal return)": "{:+.3f}".format}))
    if EVENT_NOTES:
        print(f"\nWhat to notice:\n{EVENT_NOTES}")


# ===========================================================================
# STEP 4 - ONTO THE MONTHLY PANEL
# ===========================================================================
def monthly(a: pd.DataFrame, price: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 4 - ONTO THE MONTHLY PANEL: THE LATEST ANNOUNCEMENT KNOWN AT MONTH-END")
    p = pd.read_parquet(PANEL, columns=["symbol", "ticker", "month", "eligible", "size_group"])
    p = p[p["month"] >= pd.Period("2020-06", "M")]
    last_day = pd.Series(price.index, index=price.index).groupby(price.index.to_period("M")).max()
    p["last_day"] = p["month"].map(last_day)
    p = p.dropna(subset=["last_day"])
    # Strictly BEFORE the month's last trading day: the EAR window must have
    # closed a day before the portfolio is formed at that day's close.
    sig = a[["symbol", "date", "known_after", "SUE", "revenue", "EAR"]].rename(
        columns={"symbol": "ticker", "date": "announced"}).sort_values("known_after")
    m = pd.merge_asof(p.sort_values("last_day"), sig, left_on="last_day", right_on="known_after",
                      by="ticker", direction="backward", allow_exact_matches=False)
    m["age"] = (m["last_day"] - m["announced"]).dt.days
    stale = m["age"] > MAX_AGE
    m.loc[stale, ["SUE", "revenue", "EAR"]] = np.nan
    e = m[m["eligible"]]
    t = e.groupby("size_group", observed=True)[["SUE", "revenue", "EAR"]].apply(lambda g: g.notna().mean())
    t.loc["all eligible"] = e[["SUE", "revenue", "EAR"]].notna().mean()
    print(f"Eligible company-months 2021-01 .. 2026-08 with each signal (announcement\n"
          f"at most {MAX_AGE} days old at month-end):\n")
    print(t.to_string(float_format=lambda v: f"{v:.0%}"))
    age = e.loc[e["SUE"].notna(), "age"]
    print(f"\nAge of the signal at month-end: median {age.median():.0f} days; "
          f"0-30 days {(age <= 30).mean():.0%}, 31-60 {age.between(31, 60).mean():.0%}, "
          f"61-90 {age.between(61, 90).mean():.0%}, 91+ {(age > 90).mean():.0%}")
    ex = m[(m["ticker"] == "AAPL") & m["month"].between(pd.Period("2026-01", "M"), pd.Period("2026-09", "M"))]
    print("\nApple, month by month (an announcement is used until the next one):\n")
    print(ex[["month", "last_day", "announced", "age", "SUE", "EAR"]].to_string(index=False, formatters={
        "last_day": "{:%Y-%m-%d}".format, "announced": "{:%Y-%m-%d}".format,
        "SUE": "{:+.3%}".format, "EAR": "{:+.1%}".format}))
    if MONTH_NOTES:
        print(f"\nWhat to notice:\n{MONTH_NOTES}")
    return m[["symbol", "ticker", "month", "announced", "age", "SUE", "revenue", "EAR"]]


def main() -> None:
    price, ret, market = daily()
    a, ab = per_announcement(price, ret, market)
    event_study(a, ab)
    m = monthly(a, price)
    OUT.mkdir(parents=True, exist_ok=True)
    a.to_parquet(OUT / "announcement_signals.parquet")
    m.to_parquet(OUT / "signals_monthly.parquet")


if __name__ == "__main__":
    main()
