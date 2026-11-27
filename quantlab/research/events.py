"""Event study: after something happens (an earnings announcement, a rating change...), how the stock price moves
relative to SPY.

    paths = event_paths(store, events, before=1, after=70)     # one row per event, columns are the trading day relative to the event day
    drift = excess(paths, start=3, end=66)                     # buy at the day-3 close, sell at the day-66 close, excess return relative to SPY
    group = prior_quantile_groups(events["date"], signal)     # split into 5 groups using the cut points of "the previous quarter"
    table = by_quarter(drift, group, events["date"])           # average per quarter and per group

Day 0 = the event day (if it is not a trading day, roll forward to the next trading day). The answer needs prices after
the event, so it uses
DataPortal(store, as_of=None); like panel.py, this module is a place in the platform allowed to look at the future.
Prices are fully adjusted total returns; after delisting the last close is kept (same as panel.py).
"""
import numpy as np
import pandas as pd

from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

from .panel import BENCHMARK

GROUPS = 5


def event_paths(store: Store, events: pd.DataFrame, before: int = 1, after: int = 63) -> dict[str, pd.DataFrame]:
    """events: has columns sid and date. Returns {"stock": table, "spy": table}, rows aligned with events, columns are
    -before ... after.
    Each cell is "close on day k / close on day -before". A missing price (not listed yet, data not there yet on that
    day) is empty."""
    portal = DataPortal(store, as_of=None)
    spy = int(portal.sids([BENCHMARK])[BENCHMARK])
    dates = pd.to_datetime(events["date"])
    px = portal.prices(sorted(set(events["sid"].astype(int)) | {spy}), ("close",),
                       first=portal.session_offset(dates.min().date(), -(before + 5)), adjust="total")
    px = px["close"].unstack("sid").sort_index().ffill()
    values = px.to_numpy()
    row = px.index.searchsorted(dates.to_numpy())                    # which row holds the event day (or the first trading day after it)
    col = px.columns.get_indexer(events["sid"].astype(int))
    ks = np.arange(-before, after + 1)
    at = row[:, None] + ks[None, :]
    ok = (at >= 0) & (at < len(px)) & (col[:, None] >= 0)
    at = at.clip(0, len(px) - 1)
    stock = np.where(ok, values[at, col[:, None].clip(0)], np.nan)
    bench = np.where(ok, values[at, px.columns.get_loc(spy)], np.nan)
    return {"stock": pd.DataFrame(stock / stock[:, [0]], index=events.index, columns=ks),
            "spy": pd.DataFrame(bench / bench[:, [0]], index=events.index, columns=ks)}


def excess(paths: dict[str, pd.DataFrame], start: int, end: int | None = None, cap: float = 30.0):
    """From the close on day start to the close on day end, the stock's return - SPY's return.
    end given as a number: returns one column; end=None: returns the cumulative value from start on for every day (for
    plotting curves).
    The stock's return counts at most +cap (3,000%, the same as the ruler's cap for 3 months)."""
    s, b = paths["stock"], paths["spy"]
    if end is not None:
        return (s[end] / s[start] - 1).clip(upper=cap) - (b[end] / b[start] - 1)
    later = [k for k in s.columns if k >= start]
    return (s[later].div(s[start], axis=0) - 1).clip(upper=cap) - (b[later].div(b[start], axis=0) - 1)


def prior_quantile_groups(dates: pd.Series, signal: pd.Series, groups: int = GROUPS, min_events: int = 100) -> pd.Series:
    """Split events into `groups` groups by signal (1 = lowest, groups = highest). Cut points are quantiles of all
    events of **the previous calendar quarter**:
    when an event happens, other companies in the same quarter have not announced yet and cannot be used for comparison.
    If the previous quarter has fewer than min_events events: no grouping (empty)."""
    quarter = pd.PeriodIndex(pd.to_datetime(dates), freq="Q")
    out = pd.Series(np.nan, index=signal.index)
    qs = np.arange(1, groups) / groups
    for q in quarter.unique():
        prev = signal[quarter == q - 1].dropna()
        now = signal[quarter == q].dropna()
        if len(prev) < min_events or now.empty:
            continue
        out.loc[now.index] = np.searchsorted(prev.quantile(qs).to_numpy(), now.to_numpy(), side="left") + 1
    return out


def by_quarter(value: pd.Series, group: pd.Series, dates: pd.Series, beat: bool = False) -> pd.DataFrame:
    """Average per calendar quarter (row) and group (column). beat=True: compute "the share with excess return > 0".
    Events cluster in earnings season, so average within the quarter first and then across quarters, one vote per
    quarter, and t is also computed on that series of quarters."""
    d = pd.DataFrame({"v": value, "g": group, "q": pd.PeriodIndex(pd.to_datetime(dates), freq="Q")}).dropna()
    if beat:
        d["v"] = (d["v"] > 0).astype(float)
    return d.groupby(["q", "g"])["v"].mean().unstack("g")
