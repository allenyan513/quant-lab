"""Market caps that are wrong enough to make a small company look $10B+.

P6 (and FMP's own daily series) sometimes multiply a real price by a later
share count, use a split-adjusted price, or price a preferred share as the
common (P14 check_mcap.py: DGLY $170B, NAKA $305B). No rule separates them
from real companies cleanly - every rule tried also drops real ones whose
reported shares lag (SIRI, NLY, IBKR after a split or with several share
classes) or whose float is tiny (BRK-A, CQP, CNA) - so the verdicts are kept
by hand:

  cap_reviews.csv  each company and month range looked at: `wrong` ranges get
                   `eligible` False in Data(universe="qf"); `real` ranges
                   silence the `shares` check
  suspects()       what the checks flag in one month that has no verdict
                   yet: printed by every `qf data update` and by
                   `python -m qf data check-caps`, never dropped by itself

The verdicts are hindsight about the data, not about returns: each was judged
from what was visible at the time (a price that only makes sense split-
adjusted, reported shares x price, turnover).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

REVIEWS = Path(__file__).with_name("cap_reviews.csv")
LARGE = 10e9
SHARES_X = 3.0            # cap more than 3x the latest reported shares x price ...
SHARES_TURNOVER = 0.01    # ... and under 1% of it traded a day (P14's fakes: median 0.04%)
JUMP_X = 1.5              # cap grew 1.5x more than the month's return explains (SPCX 2026-09: 2.0x)


def reviews(path: Path | str = REVIEWS) -> pd.DataFrame:
    """sid, ticker, first, last (monthly Periods; last NaT = open), verdict, reason."""
    r = pd.read_csv(path, comment="#", dtype=str, keep_default_na=False)
    bad = set(r["verdict"]) - {"wrong", "real"}
    if bad:
        raise ValueError(f"{path}: verdict is 'wrong' or 'real', not {sorted(bad)}")
    r["first"] = pd.PeriodIndex(r["first"], freq="M")
    r["last"] = pd.PeriodIndex(r["last"].replace("", None), freq="M")
    return r


def judged(monthly: pd.DataFrame, verdict: str, rev: pd.DataFrame | None = None) -> np.ndarray:
    """True for each (sid, month) row inside a range with this verdict."""
    rev = reviews() if rev is None else rev
    rev = rev[rev["verdict"] == verdict]
    r = monthly[["sid", "month"]].reset_index(drop=True).reset_index().merge(rev, on="sid")
    inside = (r["month"] >= r["first"]) & (r["last"].isna() | (r["month"] <= r["last"]))
    out = np.zeros(len(monthly), dtype=bool)
    out[r.loc[inside, "index"].to_numpy()] = True
    return out


def is_bad(monthly: pd.DataFrame, rev: pd.DataFrame | None = None) -> np.ndarray:
    return judged(monthly, "wrong", rev)


def suspects(monthly: pd.DataFrame, month, rev: pd.DataFrame | None = None) -> pd.DataFrame:
    """The eligible $10B+ companies of `month` that a check flags and no
    verdict covers: `shares` (cap > 3x reported shares x price and turnover
    < 1%/day; silenced by a `real` verdict) or `jump` (cap up 1.5x more than
    the month's return - stock-paid mergers and first months after a listing
    trip it too). For a person to look at."""
    month = pd.Period(month, "M")
    rev = reviews() if rev is None else rev
    prev = monthly.loc[monthly["month"] == month - 1, ["sid", "mcap"]].rename(columns={"mcap": "prev_mcap"})
    m = monthly[monthly["month"] == month].merge(prev, on="sid", how="left")
    m = m[m["eligible"].fillna(False).astype(bool) & (m["mcap"] >= LARGE) & ~is_bad(m, rev)].copy()
    m["shares_x"] = m["mcap"] / (m["weightedAverageShsOut"] * m["price"]).where(lambda x: x > 0)
    m["turnover"] = m["dollar_volume"] / m["trading_days"] / m["mcap"]
    m["jump_x"] = m["mcap"] / m["prev_mcap"] / (1 + m["ret"].clip(lower=-0.99))
    shares = (m["shares_x"] > SHARES_X) & (m["turnover"] < SHARES_TURNOVER) & ~judged(m, "real", rev)
    jump = m["jump_x"] > JUMP_X
    m["why"] = np.select([shares & jump, shares, jump], ["shares+jump", "shares", "jump"], "")
    cols = ["sid", "ticker", "mcap", "price", "shares_x", "turnover", "jump_x", "why"]
    return m.loc[shares | jump, cols].sort_values("mcap", ascending=False).reset_index(drop=True)


def describe(s: pd.DataFrame, month) -> str:
    if s.empty:
        return f"caps check {pd.Period(month, 'M')}: nothing new to look at"
    rows = [f"  {r.ticker:<6} {r.sid}  ${r.mcap / 1e9:,.0f}B  shares x{r.shares_x:.1f}  "
            f"turnover {r.turnover:.2%}/day  jump x{r.jump_x:.2f}  ({r.why})" for r in s.itertuples()]
    return (f"caps check {pd.Period(month, 'M')}: {len(s)} $10B+ market caps to look at "
            f"(record a verdict in qf/data/cap_reviews.csv):\n" + "\n".join(rows))
