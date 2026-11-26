"""Delistings (delistings table, invisible to algorithms, only for evaluation and simulation).

Rule: a tracked security has had no price for 5 consecutive trading days, and is also no longer in today's list:
- securities.last_date is set to its last day with a price;
- add one row to delistings: last_date the same, and known_date is also that day.
kind: FMP's delisted list (delisted-companies) has only the code and date, no reason (acquired ones are in it too), so
it is inferred by the old rule:
a close before delisting under $1, or a fall of more than half in the last 6 months, counts as delisted; otherwise
acquired (an acquired company's last price
usually sits at the deal price). With under 20 days of prices, where it cannot be judged, it counts as unknown.

Only when it is missing from the list and the price stopped does it count: if prices only stopped for a few days (a
halt, FMP missing data) it does not count, and an issue is recorded for a human to look at.
"""
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES

COLUMNS = list(TABLES["delistings"].columns)
GAP_SESSIONS = 5


def stale(last_price: pd.Series, sessions: list[date]) -> list[int]:
    """Securities whose price stopped: the last day with a price is earlier than the last GAP_SESSIONS trading days.
    Pure function.
    last_price: sid -> last day with a price. sessions: trading days up to today (ascending)."""
    if len(sessions) < GAP_SESSIONS:
        return []
    cut = pd.Timestamp(sessions[-GAP_SESSIONS])
    return sorted(int(s) for s, d in last_price.items() if pd.Timestamp(d) < cut)


def kind_of(closes: pd.Series) -> str:
    """A security's last series of closes (ascending by date) -> acquired / delisted / unknown. Pure function."""
    closes = closes.dropna()
    if len(closes) < 20:
        return "unknown"
    last = float(closes.iloc[-1])
    half_year = closes.iloc[-126:] if len(closes) >= 126 else closes
    dead = last < 1.0 or last < 0.5 * float(half_year.iloc[0])
    return "delisted" if dead else "acquired"


def delisting_rows(sids: list[int], prices: pd.DataFrame) -> pd.DataFrame:
    """The delistings rows to write. prices: closes of these securities over the last half year or so (sid, date,
    close). Pure function."""
    rows = []
    for sid in sids:
        p = prices[prices["sid"] == sid].sort_values("date")
        if p.empty:
            continue
        last = p["date"].iloc[-1]
        rows.append({"sid": sid, "last_date": last, "kind": kind_of(p["close"]),
                     "known_date": last})
    return pd.DataFrame(rows, columns=COLUMNS)
