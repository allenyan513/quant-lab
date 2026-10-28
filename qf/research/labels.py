"""Forward returns: what a score made at a month end is judged against.

Labels are the one place research looks into the future - on purpose, and
only here. They come from the simulator's data (Data(engine=True)), never
through a Context, so a scoring function still cannot see them.

    monthly_returns(data)        months x sids: the return EARNED in each complete month
    forward(data, h)             decision months x sids: the next h months, compounded

kind="qf": built from qf's daily prices (each day's return in the month's
           listing) plus the delisting return in the last trading month.
kind="p6": P6's ret_next (also with delisting; glitch months blanked,
           capped at +1,000%) - to reproduce P8-P12 exactly.
As P8 (single_factor.ahead): a company that delists inside an h-month
window keeps its delisting return and is cash (0%) after it; a window that
runs past the data is left out.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qf.data.context import Data


def monthly_returns(data: Data, kind: str = "qf") -> pd.DataFrame:
    if kind == "p6":
        r = data.table("p6_legacy").pivot(index="month", columns="sid", values="ret_next")
        r.index = r.index + 1                                # ret_next of m is earned in m + 1
        return r.sort_index()
    if kind != "qf":
        raise ValueError(f"kind is 'qf' or 'p6', not {kind!r}")
    p = data.table("prices_daily")
    month = p["date"].dt.to_period("M")
    logret = np.log1p(p["ret"].fillna(0.0))
    r = np.expm1(logret.groupby([month, p["sid"]]).sum()).unstack()
    # The first month a company appears has no previous close to start from.
    first = p.groupby("sid")["date"].min().dt.to_period("M")
    for sid, m in first.items():
        r.loc[m, sid] = np.nan
    # Only complete months: with daily updates the store usually ends inside a
    # month (Oct 1-27 is not "October's return"), as Calendar.month_ends rules.
    ends = data.calendar.month_ends()
    r = r[r.index <= ends[-1].to_period("M")] if len(ends) else r.iloc[0:0]
    d = data.table("delistings")
    hit = d[d["delist_return"] != 0]
    for sid, last, extra in zip(hit["sid"], pd.to_datetime(hit["last_trade"]).dt.to_period("M"), hit["delist_return"]):
        if sid in r.columns and last in r.index and pd.notna(r.loc[last, sid]):
            r.loc[last, sid] = (1 + r.loc[last, sid]) * (1 + extra) - 1
    return r.sort_index()


def forward(data: Data, h: int = 1, kind: str = "qf", monthly: pd.DataFrame | None = None) -> pd.DataFrame:
    """Return over the h months AFTER each decision month m (m+1 .. m+h)."""
    r = (monthly if monthly is not None else monthly_returns(data, kind)).shift(-1)   # row m holds month m+1
    r = r.iloc[:-1] if len(r) else r
    total = np.log1p(r.fillna(0.0))[::-1].rolling(h).sum()[::-1]
    out = np.expm1(total).where(r.notna())
    last = r.index[r.notna().any(axis=1)].max()
    return out[out.index <= last - (h - 1)]
