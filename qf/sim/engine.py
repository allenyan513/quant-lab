"""The backtest engine: one session at a time.

Each session, in this order:
  1. the day's returns move the holdings (weights drift; a company on its
     last trading day also gets its delisting return - forced -30%,
     acquisition 0 - and its money turns into cash);
  2. financing accrues on what is held (borrow fees on shorts, the margin
     loan; financing.py) and a margin call cuts the book back if needed;
     then a target decided earlier is traded, if the fill timing says today;
  3. on a schedule day, the strategy decides at today's close (it sees a
     Context of this session only) and, with fill="same_close", trades now.

Holdings are weights of the portfolio's value, plus cash. Trading from
weights w to target t costs what the cost model charges for |t - w| (by
company size at the decision; with costs.Impact also by the trade's dollar
size against the stock's volume); turnover = sum(|t - w|) / 2.

Fill timing (design doc section 2):
  same_close  trade at the decision's own close - the research convention
              of P5-P12 (as if the decision were made a moment before it)
  next_close  trade at the next session's close - what a person who runs
              the model after the close can actually do (the default)
  next_open   trade at the next session's open: the night's move goes to the
              old holdings, the day's to the new ones

At the fill the strategy's execution rules (step 5, strategy/execution.py)
pick what is actually traded: with min_trade, a holding whose weight would
move by less than that keeps its drifted weight. Risk rules (step 4) are
already in the target: Strategy.decide() applies them. A margin call is
the broker's trade, not the strategy's, and skips both.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from qf.data.context import Context, Data
from qf.sim.costs import Costs, SizeTier
from qf.sim.financing import Financing
from qf.strategy.base import FILLS, Strategy


@dataclass
class Result:
    strategy: dict
    fill: str
    costs: dict
    daily: pd.DataFrame                     # per session: nav, ret, cost, turnover, cash, holdings,
                                            # long, short, financing, margin_call
    trades: pd.DataFrame                    # per fill and company: weight before / after, cost
    targets: dict[pd.Timestamp, pd.Series] = field(repr=False)
    financing: dict | None = None

    @property
    def decisions(self) -> pd.DatetimeIndex:
        return pd.DatetimeIndex(sorted(self.targets))

    def monthly(self) -> pd.Series:
        """Net return of each calendar month after the first decision,
        measured from month-end NAV to month-end NAV (the first month from
        the first decision's close)."""
        nav = self.daily["nav"]
        ends = nav.groupby(nav.index.to_period("M")).tail(1)
        ends = ends[ends.index >= self.decisions[0]]
        base = pd.concat([nav.loc[[self.decisions[0]]], ends[ends.index > self.decisions[0]]])
        out = base.pct_change().iloc[1:]
        out.index = out.index.to_period("M")
        return out

    def turnover_per_year(self) -> float:
        """One-way turnover, setup trade excluded (as P9 / P10)."""
        t = self.daily["turnover"]
        first_fill = t[t > 0].index.min()
        months = len(self.monthly())
        return float(t.drop(first_fill).sum() / months * 12) if months else float("nan")


def _hold_until(strategy: Strategy, cal, last_decision: pd.Timestamp) -> pd.Timestamp:
    """Hold the last target until the next scheduled date (one more period)."""
    nxt = strategy.schedule.dates(cal, last_decision + pd.Timedelta(days=1), None)
    return nxt[0] if len(nxt) else cal.last


def simulate(strategy: Strategy, data: Data, start, end, costs: Costs | None = None,
             fill: str | None = None, financing: Financing | None = None) -> Result:
    costs = costs if costs is not None else SizeTier()
    financing = financing if financing is not None else Financing()
    fill = fill or strategy.fill
    if fill not in FILLS:
        raise ValueError(f"fill must be one of {FILLS}, not {fill!r}")
    cal = data.calendar
    decisions = strategy.schedule.dates(cal, start, end)
    if not len(decisions):
        raise ValueError(f"no {strategy.schedule!r} dates between {start} and {end}")
    sessions = cal.sessions(decisions[0], _hold_until(strategy, cal, decisions[-1]))
    decide_on = set(decisions)

    ret = data.matrix("ret")
    if fill == "next_open":
        intraday = (data.matrix("adj_close") / data.matrix("adj_open") - 1)
    if not data.engine:
        raise ValueError("simulate needs Data(engine=True): it reads delistings (strategies still cannot)")
    d = data.table("delistings")
    last_day = dict(zip(d["sid"], pd.to_datetime(d["last_trade"])))
    delist_ret = dict(zip(d["sid"], d["delist_return"]))

    execution = strategy.execution
    w = pd.Series(dtype=float)
    cash, nav = 1.0, 1.0
    pending: tuple[pd.Series, pd.Series] | None = None
    rows, trades, targets = [], [], {}
    fees = pd.Series(dtype=float)                       # borrow fee a year of each holding
    info_last = None
    rf = financing.rf_by_session(data, sessions)

    def row_of(day) -> pd.Series:
        return ret.loc[day] if day in ret.index else pd.Series(dtype=float)

    def move(r: pd.Series) -> None:
        nonlocal w, cash, nav
        if w.empty:
            return
        r = r.reindex(w.index).fillna(0.0)
        growth = float((w * (1 + r)).sum() + cash)
        w, cash, nav = w * (1 + r) / growth, cash / growth, nav * growth

    def trade(day, target: pd.Series, info: pd.DataFrame) -> tuple[float, float]:
        nonlocal w, cash, nav, fees
        delta = target.sub(w, fill_value=0.0)
        charged = costs.charge(delta, info, getattr(costs, "aum", 1.0) * nav)
        cost = float(charged["cost"].sum())
        trades.append(pd.DataFrame({"date": day, "sid": delta.index,
                                    "before": w.reindex(delta.index).fillna(0).to_numpy(),
                                    "after": target.reindex(delta.index).fillna(0).to_numpy(),
                                    **{c: charged[c].to_numpy() for c in charged.columns}}))
        nav *= 1 - cost
        w = target[target != 0].copy()
        cash = 1.0 - float(w.sum())
        fees = financing.fee_rates(info, w.index)
        return cost, float(delta.abs().sum() / 2)

    def rebalance(day, target: pd.Series, info: pd.DataFrame) -> tuple[float, float]:
        return trade(day, execution.trades(w, target), info)

    for day in sessions:
        nav_before = nav
        cost_today = turnover_today = 0.0
        r = row_of(day)
        if pending is not None and fill == "next_open":
            intra = intraday.loc[day] if day in intraday.index else pd.Series(dtype=float)
            intra = intra.reindex(r.index).fillna(0.0)
            move((1 + r) / (1 + intra) - 1)                        # the night, old holdings
            c, t = rebalance(day, *pending)
            cost_today, turnover_today, pending = cost_today + c, turnover_today + t, None
            move(intra)                                           # the day, new holdings
        else:
            move(r)
        # Delisting: the last trading day carries the delisting return; then cash.
        gone = [s for s in w.index if last_day.get(s) == day]
        if gone:
            extra = pd.Series({s: delist_ret[s] for s in gone})
            hit = w[gone] * extra
            nav *= 1 + float(hit.sum())
            w = w.copy()
            w[gone] = w[gone] * (1 + extra)
            w, cash = w / (1 + float(hit.sum())), cash / (1 + float(hit.sum()))
            cash += float(w[gone].sum())
            w = w.drop(gone)
        carry = financing.carry(w.to_numpy(), fees.reindex(w.index).to_numpy(), cash, rf[day]) if len(w) else 0.0
        if carry:
            nav *= 1 + carry
            w, cash = w / (1 + carry), (cash + carry) / (1 + carry)
        called = bool(len(w)) and financing.called(w.to_numpy())
        if called:                                                # the broker cuts the book back
            c, t = trade(day, financing.limit(w), info_last)
            cost_today, turnover_today = cost_today + c, turnover_today + t
        if pending is not None and fill == "next_close":
            c, t = rebalance(day, *pending)
            cost_today, turnover_today, pending = cost_today + c, turnover_today + t, None
        if day in decide_on:
            ctx = Context(data, day, portfolio=w.copy())
            target = strategy.decide(ctx)
            if target is not None:
                target = financing.limit(target[target != 0].astype(float))
                targets[day] = target
                info = info_last = costs.prepare(ctx, target.index.union(w.index))
                if fill == "same_close":
                    c, t = rebalance(day, target, info)
                    cost_today, turnover_today = cost_today + c, turnover_today + t
                else:
                    pending = (target, info)
        rows.append({"date": day, "nav": nav, "ret": nav / nav_before - 1, "cost": cost_today,
                     "turnover": turnover_today, "cash": cash, "holdings": int(len(w)),
                     "long": float(w[w > 0].sum()), "short": float(-w[w < 0].sum()), "financing": -carry,
                     "margin_call": called})

    daily = pd.DataFrame(rows).set_index("date")
    tr = pd.concat(trades, ignore_index=True) if trades else pd.DataFrame(
        columns=["date", "sid", "before", "after", "cost"])
    return Result(strategy=strategy.describe(), fill=fill, costs=costs.describe(), daily=daily,
                  trades=tr, targets=targets, financing=financing.describe())
