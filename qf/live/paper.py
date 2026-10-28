"""影子账本 (shadow ledger): the same strategy file, decided on today's data,
written down before the future happens - and booked here, never sent to a
broker.

    python -m qf data update                       # data through the last session
    python -m qf shadow run sue_large_caps          # a decision at the last month end
    python -m qf shadow mark sue_large_caps         # fill, then mark to the latest session
    python -m qf shadow status sue_large_caps       # NAV, months, vs benchmarks and backtest
    python -m qf shadow check sue_large_caps        # each decision vs the backtest's, company by company

run    marks the account to the decision day, asks the strategy for target
       weights (through a Context of that close, like the backtest; risk
       rules included), applies its execution rules (min_trade) to the
       holdings, turns the result into whole shares at that close, and
       writes the decision and an order list. The orders wait for their fill session.
mark   walks the sessions since the last mark: on the fill session (the next
       close for fill="next_close") the orders are filled at that close
       with P5's costs; every session the positions grow by their total
       return; a delisting pays its delisting return and turns into cash.

Prices: the latest stored adjusted close, which for the newest sessions is
the real close (dividends since then aside). No order goes to a broker:
`orders/<date>.csv` is there for a person to place by hand, if they decide to.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qf.backtest import code_version
from qf.data.context import Context, Data
from qf.live.ledger import Ledger, State
from qf.sim.costs import Costs, NoCosts, SizeTier
from qf.sim.engine import simulate
from qf.strategy.base import Strategy
from qf.strategy.benchmark import HoldUniverse

# $1M (2026-10-26): with ~146 names, $100k rounded down to whole shares left ~16% in cash; $1M leaves ~0.2%.
ACCOUNT = 1_000_000.0


def _fill_session(cal, decided: pd.Timestamp, fill: str) -> pd.Timestamp:
    return decided if fill == "same_close" else cal.offset(decided, 1)


def mark(strategy: Strategy, through=None, data: Data | None = None, costs: Costs | None = None,
         ledger: Ledger | None = None) -> State:
    data = data or Data(engine=True)
    costs = costs or SizeTier()
    ledger = ledger or Ledger(strategy.name)
    state = ledger.load()
    cal = data.calendar
    through = cal.on_or_before(through or cal.last)
    if state.last_marked is None:
        return state
    ret = data.matrix("ret")
    close = data.matrix("adj_close")
    dl = data.table("delistings")
    last_day = dict(zip(dl["sid"], pd.to_datetime(dl["last_trade"])))
    extra = dict(zip(dl["sid"], dl["delist_return"]))
    fill = ledger.registration()["fill"]
    marks, fills = [], []
    for day in cal.sessions(pd.Timestamp(state.last_marked) + pd.Timedelta(days=1), through):
        r = ret.loc[day] if day in ret.index else pd.Series(dtype=float)
        for sid in list(state.positions):
            state.positions[sid] *= 1 + (0.0 if pd.isna(r.get(sid)) else float(r.get(sid)))
            if last_day.get(sid) == day:
                state.cash += state.positions.pop(sid) * (1 + extra[sid])
        if state.pending and _fill_session(cal, pd.Timestamp(state.pending), fill) == day:
            fills.append(_fill(state, ledger.decision(state.pending), close.loc[day], day, costs))
            state.pending = None
        marks.append({"date": day, "nav": state.nav, "cash": state.cash, "positions": len(state.positions)})
        state.last_marked = f"{day:%Y-%m-%d}"
    if fills:
        ledger.append("fills.csv", pd.concat(fills, ignore_index=True))
    if marks:
        ledger.append("marks.csv", pd.DataFrame(marks))
    ledger.save(state)
    return state


def _fill(state: State, decision: pd.DataFrame, close: pd.Series, day: pd.Timestamp, costs: Costs) -> pd.DataFrame:
    """Trade every order at this session's close; positions become whole shares."""
    rows = []
    rate = decision.set_index("sid")["cost_rate"]
    for _, d in decision.iterrows():
        sid, q = d["sid"], int(d["order_shares"])
        price = float(close.get(sid, np.nan))
        have = state.positions.get(sid, 0.0)
        if not np.isfinite(price):
            if q > 0:
                continue                                       # no price that session (delisted?): no buy
            price = float(d["price"])                          # a sale at the decision's price
        # Buy / sell q whole shares at this close; a target of 0 sells all, fractions too.
        target_value = 0.0 if d["target_shares"] == 0 else have + q * price
        traded = target_value - have
        cost = abs(traded) * float(rate.get(sid, 0.0))
        state.cash -= traded + cost
        if target_value > 0:
            state.positions[sid] = target_value
            state.tickers[sid] = d["ticker"]
        else:
            state.positions.pop(sid, None)
        if q:
            rows.append({"date": day, "sid": sid, "ticker": d["ticker"], "shares": q, "price": price, "cost": cost})
    return pd.DataFrame(rows, columns=["date", "sid", "ticker", "shares", "price", "cost"])


def run(strategy: Strategy, as_of=None, account: float = ACCOUNT, data: Data | None = None,
        costs: Costs | None = None, ledger: Ledger | None = None, force: bool = False) -> pd.DataFrame:
    data = data or Data(engine=True)
    costs = costs or SizeTier()
    ledger = ledger or Ledger(strategy.name)
    cal = data.calendar
    as_of = cal.on_or_before(as_of or cal.last)
    if not force and as_of not in set(strategy.schedule.dates(cal, as_of, as_of)):
        raise ValueError(f"{as_of:%Y-%m-%d} is not a {strategy.schedule!r} date (latest data: {cal.last:%Y-%m-%d}); "
                         "update the data first, or pass force=True")
    if not ledger.exists:
        state = ledger.register({**strategy.describe(), "registered": f"{pd.Timestamp.now():%Y-%m-%d %H:%M}",
                                 "first_decision": f"{as_of:%Y-%m-%d}", "code_version": code_version(),
                                 "data_version": data.store.version(), "costs": costs.describe()}, account)
        state.last_marked = f"{as_of:%Y-%m-%d}"
        ledger.save(state)
    state = mark(strategy, as_of, data, costs, ledger)
    if state.pending:
        raise RuntimeError(f"the decision of {state.pending} is not filled yet - run mark after its fill session")
    nav = state.nav
    weights = pd.Series({s: v / nav for s, v in state.positions.items()}, dtype=float)
    ctx = Context(data, as_of, portfolio=weights)
    target = strategy.decide(ctx)
    if target is None:
        return pd.DataFrame()
    close = data.matrix("adj_close").loc[as_of]
    sids = target.index.union(pd.Index(list(state.positions)))
    price = close.reindex(sids)
    ticker = data.table("listings").sort_values("month").drop_duplicates("sid", keep="last").set_index("sid")["ticker"]
    # Step 5 (strategy/execution.py), the backtest's rule on today's holdings: a change
    # under min_trade is not ordered, and the buys give way if that leaves too little cash.
    trade_to = strategy.execution.trades(weights, target)
    want = np.floor(trade_to.reindex(sids).fillna(0) * nav / price).fillna(0).astype(int)
    have = pd.Series({s: state.positions.get(s, 0.0) for s in sids}) / price
    order = (want - np.round(have.fillna(0))).astype(int)
    order[order.index.isin(strategy.execution.small(weights, target))] = 0     # not a share of rounding either
    rates = costs.rate(ctx.mcap(sids))
    decision = pd.DataFrame({"sid": sids, "ticker": ticker.reindex(sids).fillna(pd.Series(state.tickers)).to_numpy(),
                             "target_weight": target.reindex(sids).fillna(0).to_numpy(), "price": price.to_numpy(),
                             "target_shares": want.to_numpy(), "current_shares": have.round(2).to_numpy(),
                             "order_shares": order.to_numpy(), "cost_rate": rates.reindex(sids).to_numpy()})
    ledger.write_decision(as_of, decision)
    state.pending = f"{as_of:%Y-%m-%d}"
    ledger.save(state)
    if strategy.fill == "same_close":
        mark(strategy, as_of, data, costs, ledger)
    return decision


def compare(strategy: Strategy, data: Data | None = None, ledger: Ledger | None = None) -> pd.DataFrame:
    """Every marked session: the ledger's NAV and, over the same sessions,
    the strategy's own backtest and the two universe benchmarks (no costs),
    all 1.0 at the first decision's close. Empty before the first mark."""
    data = data or Data(engine=True)
    ledger = ledger or Ledger(strategy.name)
    reg, state = ledger.registration(), ledger.load()
    marks = ledger.table("marks.csv")
    if marks.empty:
        return pd.DataFrame(columns=["paper", "backtest", "universe_equal", "universe_size"])
    first, end = reg["first_decision"], state.last_marked
    days = pd.DatetimeIndex([pd.Timestamp(first), *marks["date"]])
    out = pd.DataFrame(index=days)
    out["paper"] = pd.concat([pd.Series([reg["account"]], index=days[:1]), marks.set_index("date")["nav"]]).to_numpy() \
        / reg["account"]
    runs = {"backtest": simulate(strategy, data, first, end, fill=reg["fill"])}
    for w in ("equal", "size"):
        runs[f"universe_{w}"] = simulate(HoldUniverse(strategy, w), data, first, end, costs=NoCosts(), fill=reg["fill"])
    for k, r in runs.items():
        nav = r.daily["nav"]
        out[k] = (nav / nav.loc[pd.Timestamp(first)]).reindex(days).to_numpy()
    out.index.name = "date"
    return out


def check(strategy: Strategy, day: str, data: Data | None = None, ledger: Ledger | None = None) -> pd.DataFrame:
    """One decision in the ledger against the backtest's decision on the
    same date with the data as it is now (the backtest runs from the first
    decision, so a strategy that looks at its holdings sees the same path).
    A row per company either one holds: the two target weights, status
    (same / weight / paper only / backtest only) and whether the company is
    in the strategy's universe of that date now. The ledger and the
    backtest should agree; where they do not, the data changed since (a
    restated cap, a new verdict, a late earnings row) or the code did."""
    data = data or Data(engine=True)
    ledger = ledger or Ledger(strategy.name)
    reg = ledger.registration()
    bt = simulate(strategy, data, reg["first_decision"], day, fill=reg["fill"])
    theirs = bt.targets.get(pd.Timestamp(day), pd.Series(dtype=float))
    dec = ledger.decision(day).set_index("sid")
    mine = dec["target_weight"]
    mine, theirs = mine[mine != 0], theirs[theirs != 0]
    sids = mine.index.union(theirs.index)
    out = pd.DataFrame({"paper": mine.reindex(sids).fillna(0.0), "backtest": theirs.reindex(sids).fillna(0.0)})
    both = (out["paper"] != 0) & (out["backtest"] != 0)
    same = both & ((out["paper"] - out["backtest"]).abs() < 1e-6)
    out["status"] = np.select([same, both, out["paper"] != 0], ["same", "weight", "paper only"], "backtest only")
    ticker = data.table("listings").sort_values("month").drop_duplicates("sid", keep="last").set_index("sid")["ticker"]
    out.insert(0, "ticker", dec["ticker"].reindex(sids).fillna(ticker.reindex(sids)))
    out["in_universe"] = out.index.isin(strategy.universe(Context(data, pd.Timestamp(day))))
    out.index.name = "sid"
    return out.sort_values(["status", "paper", "backtest"], ascending=[False, False, False])


def status(strategy: Strategy, data: Data | None = None, ledger: Ledger | None = None) -> dict:
    """The ledger's NAV against the strategy's own backtest and the two
    universe benchmarks over the same sessions (compare)."""
    data = data or Data(engine=True)
    ledger = ledger or Ledger(strategy.name)
    reg, state = ledger.registration(), ledger.load()
    out = {"registered": reg["registered"], "first_decision": reg["first_decision"], "nav": state.nav,
           "cash": state.cash, "positions": len(state.positions), "last_marked": state.last_marked,
           "pending": state.pending}
    c = compare(strategy, data, ledger)
    if c.empty:
        return out
    last = c.iloc[-1]
    out["return since start"] = float(last["paper"] - 1)
    out["backtest return, same period"] = float(last["backtest"] - 1)
    for w in ("equal", "size"):
        out[f"universe {w}, same period"] = float(last[f"universe_{w}"] - 1)
    return out
