"""The fast path: the same accounting as engine.simulate, on numpy arrays.

    from qf.sim.fast import simulate_fast, simulate_weights

    simulate_fast(strategy, data, start, end)      # a drop-in for simulate()
    simulate_weights(weights, data)                # weights: decision dates x sids, made in bulk

engine.simulate keeps the holdings as a pandas Series and moves it one
session at a time - clear, and fast enough for monthly rebalancing of a
few hundred stocks. Daily rebalancing of thousands of stocks over ten
years spends its time in pandas bookkeeping. Here the holdings are one
dense array over every company (a column of the price matrix), so a
session is a few vector operations; pandas is only touched where the
strategy or the cost model needs it.

simulate_fast gives the same numbers as simulate (tests/test_fast.py
checks every session's NAV to 1e-12). The strategy still decides one date
at a time and still sees its drifted holdings in ctx.portfolio.

simulate_weights skips the Strategy altogether: give it the target weights
for every decision date - e.g. computed for all dates at once from a score
matrix - and it trades and marks them with the same rules. It cannot see
its own holdings (the targets were fixed in advance), which is exactly
what makes it vectorisable.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qf.data.context import Context, Data
from qf.sim.costs import Costs, SizeTier
from qf.sim.engine import Result, _hold_until
from qf.sim.financing import Financing
from qf.strategy.base import FILLS, Strategy
from qf.strategy.execution import Execution


class _Book:
    """Dense holdings over a growing list of companies."""

    def __init__(self, sids: pd.Index) -> None:
        self.names = np.asarray(sids, dtype=object)
        self.lookup = pd.Index(self.names)
        self.w = np.zeros(len(self.names))
        self.held = np.zeros(len(self.names), dtype=bool)       # mirrors the Series engine's index
        self.fee = np.zeros(len(self.names))                    # borrow fee a year

    def index(self, sids) -> np.ndarray:
        j = self.lookup.get_indexer(pd.Index(sids, dtype=object))
        if (j < 0).any():
            new = pd.Index(sids, dtype=object)[j < 0].unique()
            self.names = np.concatenate([self.names, np.asarray(new, dtype=object)])
            self.lookup = pd.Index(self.names)
            self.w = np.concatenate([self.w, np.zeros(len(new))])
            self.held = np.concatenate([self.held, np.zeros(len(new), dtype=bool)])
            self.fee = np.concatenate([self.fee, np.zeros(len(new))])
            j = self.lookup.get_indexer(pd.Index(sids, dtype=object))
        return j

    def series(self) -> pd.Series:
        j = np.nonzero(self.held)[0]
        return pd.Series(self.w[j], index=pd.Index(self.names[j], dtype=object))


def _row(mat: np.ndarray, i: int, n: int, raw: bool = False) -> np.ndarray:
    """Session row i of a matrix, padded to n companies; NaN -> 0 unless raw."""
    out = np.full(n, np.nan) if raw else np.zeros(n)
    if i >= 0:
        r = mat[i]
        out[:len(r)] = r if raw else np.nan_to_num(r, nan=0.0)
    return out


def _run(decide, decisions: pd.DatetimeIndex, sessions: pd.DatetimeIndex, data: Data, costs: Costs,
         fill: str, describe: dict, financing: Financing | None = None,
         execution: Execution | None = None) -> Result:
    financing = financing if financing is not None else Financing()
    execution = execution if execution is not None else Execution()
    if fill not in FILLS:
        raise ValueError(f"fill must be one of {FILLS}, not {fill!r}")
    if not data.engine:
        raise ValueError("simulate needs Data(engine=True): it reads delistings (strategies still cannot)")
    ret_df = data.matrix("ret")
    ret = ret_df.to_numpy(dtype=float)
    pos = np.searchsorted(ret_df.index.to_numpy(), sessions.to_numpy())
    pos = np.where((pos < len(ret_df)) & (ret_df.index.to_numpy()[np.minimum(pos, len(ret_df) - 1)]
                                          == sessions.to_numpy()), pos, -1)
    if fill == "next_open":
        intra_df = data.matrix("adj_close") / data.matrix("adj_open") - 1
        intra = intra_df.reindex(index=ret_df.index, columns=ret_df.columns).to_numpy(dtype=float)
    book = _Book(ret_df.columns)
    d = data.table("delistings")
    gone_on: dict[pd.Timestamp, list] = {}
    for sid, last in zip(d["sid"], pd.to_datetime(d["last_trade"])):
        gone_on.setdefault(last, []).append(sid)
    delist_ret = dict(zip(d["sid"], d["delist_return"]))
    decide_on = set(decisions)

    cash, nav = 1.0, 1.0
    pending = None
    rows, trades, targets = [], [], {}
    info_last = None
    rf = financing.rf_by_session(data, sessions).to_numpy()

    def move(r: np.ndarray) -> None:
        nonlocal cash, nav
        if not book.held.any():
            return
        grown = book.w * (1 + r)
        growth = float(grown[book.held].sum() + cash)
        book.w, cash, nav = grown / growth, cash / growth, nav * growth

    def trade(day, target: pd.Series, info) -> tuple[float, float]:
        nonlocal cash, nav
        tj = book.index(target.index)
        tw = np.zeros(len(book.w))
        tw[tj] = target.to_numpy()
        j = np.nonzero(book.held | (tw != 0))[0]
        before = np.where(book.held[j], book.w[j], 0.0)
        delta = pd.Series(tw[j] - before, index=pd.Index(book.names[j], dtype=object))
        charged = costs.charge(delta, info, getattr(costs, "aum", 1.0) * nav)
        cost = float(charged["cost"].sum())
        trades.append({"date": np.full(len(j), day), "sid": book.names[j], "before": before, "after": tw[j],
                       **{c: charged[c].to_numpy() for c in charged.columns}})
        nav *= 1 - cost
        book.w, book.held = tw, tw != 0
        cash = 1.0 - float(tw.sum())
        held = np.nonzero(book.held)[0]
        book.fee[:] = 0.0
        book.fee[held] = financing.fee_rates(info, pd.Index(book.names[held], dtype=object)).to_numpy()
        return cost, float(np.abs(delta.to_numpy()).sum() / 2)

    def rebalance(day, target: pd.Series, info) -> tuple[float, float]:
        if execution.min_trade:                                    # engine.simulate's rule, on the book
            target = execution.trades(book.series(), target)
        return trade(day, target, info)

    for k, day in enumerate(sessions):
        nav_before = nav
        cost_today = turnover_today = 0.0
        n = len(book.w)
        r = _row(ret, pos[k], n)
        if pending is not None and fill == "next_open":
            night = (1 + _row(ret, pos[k], n, raw=True)) / (1 + _row(intra, pos[k], n)) - 1
            move(np.nan_to_num(night, nan=0.0))                    # the night, old holdings
            c, t = rebalance(day, *pending)
            cost_today, turnover_today, pending = cost_today + c, turnover_today + t, None
            move(_row(intra, pos[k], len(book.w)))                 # the day, new holdings
        else:
            move(r)
        out = gone_on.get(day)
        j = book.lookup.get_indexer(pd.Index(out, dtype=object)) if out else np.array([], dtype=np.int64)
        j = j[j >= 0]
        j = j[book.held[j]]
        if len(j):
            out = list(book.names[j])
            extra = np.array([delist_ret[s] for s in out])
            hit = float((book.w[j] * extra).sum())
            nav *= 1 + hit
            book.w[j] *= 1 + extra
            book.w /= 1 + hit
            cash = cash / (1 + hit) + float(book.w[j].sum())
            book.w[j], book.held[j] = 0.0, False
        h = book.held
        carry = financing.carry(book.w[h], book.fee[h], cash, rf[k]) if h.any() else 0.0
        if carry:
            nav *= 1 + carry
            book.w, cash = book.w / (1 + carry), (cash + carry) / (1 + carry)
        called = bool(h.any()) and financing.called(book.w[h])
        if called:                                                 # the broker cuts the book back
            c, t = trade(day, financing.limit(book.series()), info_last)
            cost_today, turnover_today = cost_today + c, turnover_today + t
        if pending is not None and fill == "next_close":
            c, t = rebalance(day, *pending)
            cost_today, turnover_today, pending = cost_today + c, turnover_today + t, None
        if day in decide_on:
            portfolio = book.series()
            got = decide(day, portfolio)
            if got is not None:
                ctx, target = got
                target = financing.limit(target[target != 0].astype(float))
                targets[day] = target
                info = info_last = costs.prepare(ctx, target.index.union(portfolio.index))
                if fill == "same_close":
                    c, t = rebalance(day, target, info)
                    cost_today, turnover_today = cost_today + c, turnover_today + t
                else:
                    pending = (target, info)
        wh = book.w[book.held]
        rows.append((day, nav, nav / nav_before - 1, cost_today, turnover_today, cash, int(book.held.sum()),
                     float(wh[wh > 0].sum()), float(-wh[wh < 0].sum()), -carry, called))

    daily = pd.DataFrame(rows, columns=["date", "nav", "ret", "cost", "turnover", "cash", "holdings", "long",
                                        "short", "financing", "margin_call"]).set_index("date")
    if trades:
        tr = pd.DataFrame({c: np.concatenate([t[c] for t in trades]) for c in trades[0]})
    else:
        tr = pd.DataFrame(columns=["date", "sid", "before", "after", "cost"])
    return Result(strategy=describe, fill=fill, costs=costs.describe(), daily=daily, trades=tr, targets=targets,
                  financing=financing.describe())


def simulate_fast(strategy: Strategy, data: Data, start, end, costs: Costs | None = None,
                  fill: str | None = None, financing: Financing | None = None) -> Result:
    """engine.simulate, the same numbers, faster."""
    costs = costs if costs is not None else SizeTier()
    cal = data.calendar
    decisions = strategy.schedule.dates(cal, start, end)
    if not len(decisions):
        raise ValueError(f"no {strategy.schedule!r} dates between {start} and {end}")
    sessions = cal.sessions(decisions[0], _hold_until(strategy, cal, decisions[-1]))

    def decide(day, portfolio):
        ctx = Context(data, day, portfolio=portfolio)
        target = strategy.decide(ctx)
        return None if target is None else (ctx, target)

    return _run(decide, decisions, sessions, data, costs, fill or strategy.fill, strategy.describe(), financing,
                strategy.execution)


def simulate_weights(weights, data: Data, end=None, costs: Costs | None = None, fill: str = "next_close",
                     name: str = "weights", financing: Financing | None = None) -> Result:
    """Trade a table of target weights (decision sessions x sids, rows that
    are all NaN or 0 = go to cash) and hold the last row until `end`
    (default: the calendar's last session)."""
    costs = costs if costs is not None else SizeTier()
    w = weights if isinstance(weights, pd.DataFrame) else pd.DataFrame(weights).T
    w = w.sort_index()
    w.index = pd.DatetimeIndex(w.index).normalize()
    cal = data.calendar
    bad = [d for d in w.index if not cal.is_session(d)]
    if bad:
        raise ValueError(f"{len(bad)} decision dates are not sessions, e.g. {bad[0]:%Y-%m-%d}")
    sessions = cal.sessions(w.index[0], end if end is not None else cal.last)
    rows = {day: row for day, row in w.iterrows()}

    def decide(day, portfolio):
        return Context(data, day, portfolio=portfolio), rows[day].dropna()

    describe = {"name": name, "class": "qf.sim.fast.simulate_weights", "params": {},
                "schedule": f"{len(w)} given dates", "fill": fill}
    return _run(decide, w.index, sessions, data, costs, fill, describe, financing)
