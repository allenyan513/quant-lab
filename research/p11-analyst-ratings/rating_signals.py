"""
rating_signals.py  (P11.2 - analyst rating signals, point in time)
==================================================================
No API calls: reads what check_grades.py saved, P10's earnings
announcements, P6's cached daily prices (through P10's loader) and P6's
monthly panel.

    python rating_signals.py

    STEP 1  Daily returns and the market (P10's loader, unchanged)
    STEP 2  One row per up/downgrade: direction, size, near earnings or not
    STEP 3  Are the dates right? An event study around each up/downgrade
    STEP 4  Onto the monthly panel: the signals known at month-end

The signals, for each company at the end of month t:
    net_30 / net_90   upgrades minus downgrades whose date is in the last
                      30 / 90 days - what the brokers just changed their
                      mind on (net_60 is saved too, for 11.3's decay test)
    net_away_90       the same, counting only changes made MORE than 3 days
                      after an earnings announcement - the part that is not
                      a reaction to the same news as SUE (check_grades STEP 4)
    consensus         the mean rating of all analysts (1 sell .. 5 strong buy),
                      from the monthly counts row dated t (check_grades STEP 5)
    consensus_chg     consensus now minus 3 months ago (rows t and t-3)
    The two consensus columns are kept for the record only: check_grades
    STEP 5 later found the monthly counts frozen for most of 2021-2024.
Only up/downgrades count: 'maintain' records grow with FMP's collection,
not with news (check_grades STEP 2).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p10-earnings-drift"))
import build_signals as p10  # noqa: E402  (daily(): prices, returns, the market)

PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
ANNOUNCEMENTS = ROOT / "data" / "p10" / "announcement_signals.parquet"
OUT = ROOT / "data" / "p11"
EVENT_DAYS = range(-5, 21)
NEAR_EARNINGS = 3                 # days after an announcement: a reaction to it
WINDOWS = {"net_30": 30, "net_60": 60, "net_90": 90}
CHANGE_MONTHS = 3

# What to notice, written AFTER running.
EVENT_NOTES = """\
  * 44,000 up/downgrades since 2020, slightly more down than up. 93% move one
    step (buy -> hold, hold -> sell): the size of a move carries little, so
    each change counts +1 or -1.
  * 18% come within 3 days after earnings - a reaction to the same news.
  * 6% of company-days have more than one change (brokers moving together
    after news); only 11% of those disagree."""
STUDY_NOTES = """\
  * The dates are right. The jump sits on day 0: +3.0% for upgrades, -3.8%
    for downgrades. Day -1 leans the same way (+-0.6%): some notes come out
    the evening before their date, or follow a price move - a LATE date is
    harmless. Day +1 still has +0.2% / -0.5%: notes published after day 0's
    close. The signal waits for day +1's close, so neither is used early.
  * Away from earnings the day-0 gap is 5.2 points: a rating change is news
    on its own. Near earnings it is 13.7 - mostly the earnings reaction.
  * But NO drift: after day +1 the gap between upgrades and downgrades is
    -0.03% (days +2..+5) and -0.10% (+6..+20). Both then trail the EW market
    alike (~-1.3%, the skew effect from P10). In 2020-2026 the market prices
    a rating change in within two days; Womack (1996) found weeks of drift.
  * A warning for 11.3: a month-end signal arrives 0-30 days after the jump.
    If there is nothing after day +1, net_30 / net_90 will predict little."""
MONTH_NOTES = """\
  * net_90 is 0 for 80% of eligible company-months - the ties problem
    again; for large companies 47% have a change. net_30: only 9%.
  * The consensus covers 72% (large: 95%) - but the two sources agree only
    loosely (net_90 vs consensus_chg: +0.20), and the consensus level is
    unrelated to the changes (~0). (Later: the counts are mostly frozen
    before 2025 - check_grades STEP 5 - so the consensus is not used.)
  * net_away_90 keeps most of net_90 (corr 0.90): removing the changes made
    right after earnings removes only a fifth of the events.
  * Intel shows the counting: 5 upgrades in January 2026 give net_30 = 5,
    which leaves net_30 in February but stays in net_90 through March. Nvidia (62
    analysts, consensus 4.1) had no up/downgrade in 2026 at all: a stock
    everyone already likes is rarely changed."""


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ===========================================================================
# STEP 2 - ONE ROW PER UP/DOWNGRADE
# ===========================================================================
def per_event(price: pd.DataFrame, ret: pd.DataFrame, market: pd.Series) -> tuple[pd.DataFrame, np.ndarray]:
    banner("STEP 2 - ONE ROW PER UP/DOWNGRADE: DIRECTION, SIZE, NEAR EARNINGS OR NOT")
    g = pd.read_parquet(OUT / "rating_changes.parquet")
    g = g[g["action"].isin(["upgrade", "downgrade"]) & (g["date"] >= "2020-01-01")
          & g["symbol"].isin(price.columns)].copy()
    g["direction"] = np.where(g["action"] == "upgrade", 1, -1)
    g["steps"] = (g["new_score"] - g["previous_score"]).abs()
    # Near earnings: within NEAR_EARNINGS days after the company's latest announcement.
    a = pd.read_parquet(ANNOUNCEMENTS, columns=["symbol", "date"]).rename(columns={"date": "announced"})
    g = pd.merge_asof(g.sort_values("date"), a.sort_values("announced"), left_on="date",
                      right_on="announced", by="symbol", direction="backward")
    g["near_earnings"] = (g["date"] - g["announced"]).dt.days <= NEAR_EARNINGS
    dates = price.index.to_numpy()
    # Day 0 = the first trading day on or after the date (a weekend note is traded on Monday).
    day0 = np.searchsorted(dates, g["date"].to_numpy(), side="left")
    ok = (day0 >= 5) & (day0 + EVENT_DAYS.stop <= len(dates))
    g, day0 = g[ok].reset_index(drop=True), day0[ok]
    col = price.columns.get_indexer(g["symbol"])
    R, M = ret.to_numpy(), market.to_numpy()
    ab = np.stack([R[day0 + k, col] - M[day0 + k] for k in EVENT_DAYS], axis=1)
    # Usable from the close of day +1: a note published after day 0's close
    # (or on the last day itself) is not traded on.
    g["known_after"] = dates[day0 + 1]
    print(f"Up/downgrades 2020-01 .. with prices around them: {len(g):,} "
          f"({(g['direction'] > 0).mean():.0%} upgrades)\n")
    t = pd.crosstab(g["steps"].fillna(-1).astype(int).replace(-1, "?"), g["action"], margins=True)
    print("By how many steps of the 1-5 scale the rating moved:\n")
    print(t.to_string())
    print(f"\nWithin {NEAR_EARNINGS} days after an earnings announcement: {g['near_earnings'].mean():.0%}")
    same = g.groupby(["symbol", "date"])["direction"].agg(["size", lambda d: d.abs().sum() != abs(d.sum())])
    print(f"Days with more than one change for the same company: {(same['size'] > 1).mean():.1%} of "
          f"company-days; of those, brokers disagree (up AND down): {same.loc[same['size'] > 1].iloc[:, 1].mean():.0%}")
    if EVENT_NOTES:
        print(f"\nWhat to notice:\n{EVENT_NOTES}")
    return g, ab


# ===========================================================================
# STEP 3 - ARE THE DATES RIGHT?
# ===========================================================================
def event_study(g: pd.DataFrame, ab: np.ndarray) -> None:
    banner("STEP 3 - ARE THE DATES RIGHT? AN EVENT STUDY AROUND EACH UP/DOWNGRADE")
    days = np.array(list(EVENT_DAYS))
    spans = {"-5..-1": (-5, -1), "day 0": (0, 0), "day +1": (1, 1), "+2..+5": (2, 5), "+6..+20": (6, 20)}

    def window(rows: np.ndarray) -> dict:
        x = ab[rows]
        return {k: np.nansum(np.nanmean(x[:, (days >= lo) & (days <= hi)], axis=0)) for k, (lo, hi) in spans.items()}

    up, near = (g["direction"] > 0).to_numpy(), g["near_earnings"].to_numpy()
    t = {}
    for label, mask in (("away from earnings", ~near), (f"near earnings (0-{NEAR_EARNINGS} days)", near)):
        u, d = window(up & mask), window(~up & mask)
        t[(label, "upgrades")] = u
        t[(label, "downgrades")] = d
        t[(label, "difference")] = {k: u[k] - d[k] for k in u}
    t = pd.DataFrame(t).T
    print("Cumulative abnormal return (stock minus the equal-weighted market) over\n"
          "each window, upgrades vs downgrades. If FMP's dates are right, the jump\n"
          "sits on day 0 (notes come out before the open). Anything after day +1\n"
          "is drift - what a month-end signal could still catch.\n")
    print(t.to_string(float_format=lambda v: f"{v:+.2%}"))
    daily = pd.DataFrame({"upgrades": np.nanmean(ab[up], axis=0), "downgrades": np.nanmean(ab[~up], axis=0)},
                         index=days)
    print("\nDay by day, all up/downgrades (days -3 .. +5):\n")
    print(daily.loc[-3:5].T.to_string(float_format=lambda v: f"{v:+.2%}"))
    if STUDY_NOTES:
        print(f"\nWhat to notice:\n{STUDY_NOTES}")


# ===========================================================================
# STEP 4 - ONTO THE MONTHLY PANEL
# ===========================================================================
def net_by(p: pd.DataFrame, ev: pd.DataFrame, days: int) -> pd.Series:
    """Sum of direction over events with  last_day - days <= known_after < last_day."""
    ev = ev.sort_values("known_after").copy()
    ev["cum"] = ev.groupby("ticker")["direction"].cumsum()
    ev = ev[["ticker", "known_after", "cum"]]
    left = p[["ticker", "last_day"]].reset_index()

    def cum_before(when: pd.Series) -> pd.Series:
        q = left.assign(when=when).sort_values("when")
        m = pd.merge_asof(q, ev, left_on="when", right_on="known_after", by="ticker",
                          direction="backward", allow_exact_matches=False)
        return m.set_index("index")["cum"].fillna(0)

    return cum_before(left["last_day"]) - cum_before(left["last_day"] - pd.Timedelta(days=days))


def monthly(g: pd.DataFrame, price: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 4 - ONTO THE MONTHLY PANEL: THE SIGNALS KNOWN AT MONTH-END")
    p = pd.read_parquet(PANEL, columns=["symbol", "ticker", "month", "eligible", "size_group"])
    p = p[p["month"] >= pd.Period("2020-06", "M")]
    last_day = pd.Series(price.index, index=price.index).groupby(price.index.to_period("M")).max()
    p["last_day"] = p["month"].map(last_day)
    p = p.dropna(subset=["last_day"]).reset_index(drop=True)
    ev = g.rename(columns={"symbol": "ticker"})
    for name, days in WINDOWS.items():
        p[name] = net_by(p, ev, days)
    p["net_away_90"] = net_by(p, ev[~ev["near_earnings"]], 90)
    # Consensus: the counts row dated t is known at the end of t (check_grades STEP 5).
    h = pd.read_parquet(OUT / "rating_counts.parquet", columns=["symbol", "month", "analysts", "mean_score"])
    h = h.rename(columns={"symbol": "ticker", "mean_score": "consensus"})
    h = h[h["analysts"] > 0]
    before = h.assign(month=h["month"] + CHANGE_MONTHS)[["ticker", "month", "consensus"]]
    p = p.merge(h, on=["ticker", "month"], how="left")
    p = p.merge(before.rename(columns={"consensus": "consensus_before"}), on=["ticker", "month"], how="left")
    p["consensus_chg"] = p["consensus"] - p["consensus_before"]
    cols = ["net_30", "net_90", "net_away_90", "consensus", "consensus_chg"]
    e = p[p["eligible"] & (p["month"] >= pd.Period("2021-01", "M"))]
    have = {"net_*: not zero": e[["net_30", "net_90", "net_away_90"]].ne(0),
            "consensus: present": e[["consensus", "consensus_chg"]].notna()}
    t = pd.concat([v.groupby(e["size_group"], observed=True).mean() for v in have.values()], axis=1)
    t.loc["all eligible"] = pd.concat(have.values(), axis=1).mean()
    print("Eligible company-months 2021-01 .. 2026-08: the share where each signal\n"
          "says something (net: at least one up/downgrade in the window; consensus:\n"
          "an analyst count row exists):\n")
    print(t.to_string(float_format=lambda v: f"{v:.0%}"))
    print("\nHow often the 90-day net count is ...\n")
    print(e["net_90"].clip(-3, 3).value_counts(normalize=True).sort_index().rename(
        index={-3: "<= -3", 3: ">= 3"}).to_string(float_format=lambda v: f"{v:.1%}"))
    c = e[cols].corr(method="spearman")
    print("\nRank correlation between the signals (eligible company-months):\n")
    print(c.to_string(float_format=lambda v: f"{v:+.2f}"))
    ex = p[(p["ticker"] == "INTC") & p["month"].between(pd.Period("2026-01", "M"), pd.Period("2026-08", "M"))]
    print("\nIntel, month by month:\n")
    print(ex[["month", "last_day", "analysts"] + cols].to_string(index=False, formatters={
        "last_day": "{:%Y-%m-%d}".format, "consensus": "{:.2f}".format, "consensus_chg": "{:+.2f}".format,
        "analysts": "{:.0f}".format}))
    if MONTH_NOTES:
        print(f"\nWhat to notice:\n{MONTH_NOTES}")
    return p[["symbol", "ticker", "month", "analysts", "net_60"] + cols]


def main() -> None:
    price, ret, market = p10.daily()
    g, ab = per_event(price, ret, market)
    event_study(g, ab)
    m = monthly(g, price)
    OUT.mkdir(parents=True, exist_ok=True)
    g.to_parquet(OUT / "rating_events.parquet")
    m.to_parquet(OUT / "signals_monthly.parquet")


if __name__ == "__main__":
    main()
