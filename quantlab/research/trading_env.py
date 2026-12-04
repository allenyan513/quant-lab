"""Research trading environment using QuantLab's existing Broker and statistics.

The public-data adapter uses dividend-adjusted synthetic share units because
StockNet lacks a corporate-action ledger. Proportional commission/slippage are
explicit scenarios, not an assertion of live brokerage accuracy. A cash-only
Broker subclass clips unaffordable buys at execution; core fill rules are intact.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from quantlab.core import NY
from quantlab.data import calendar
from quantlab.engine.brokerage import Broker, ConstantSlippageModel, OrderStatus
from quantlab.engine.statistics import summarize
from quantlab.engine.symbol import Symbol

from .public_stocknet import FIRST, LAST, SYMBOLS, verify


@dataclass(frozen=True)
class Costs:
    commission_bps: float = 5.0
    slippage_bps: float = 5.0

    def __post_init__(self):
        if not all(math.isfinite(x) and 0 <= x < 1000 for x in (self.commission_bps, self.slippage_bps)):
            raise ValueError("Cost scenarios require finite nonnegative basis points below 1000")


DEFAULT_COSTS = Costs()


class ProportionalCommission:
    def __init__(self, bps):
        self.fraction = bps / 10_000

    def get_order_fee(self, quantity, price):
        return abs(quantity * price) * self.fraction


class CashBroker(Broker):
    """The market may downsize a buy at its actual fill price; policy never sees that price early."""

    def _fill(self, order, day, open_price):
        if order.quantity > 0:
            security = self.ctx.security_of(order.symbol)
            price = open_price + security.slippage_model.get_slippage_approximation(open_price)
            fraction = security.fee_model.fraction
            affordable = max(0, math.floor((self.cash + 1e-10) / (price * (1 + fraction))))
            order.quantity = min(order.quantity, affordable)
            if order.quantity == 0:
                order.status = OrderStatus.CANCELED
                self._event(order, "Insufficient cash; no borrowing")
                return
        super()._fill(order, day, open_price)
        if self.cash < -1e-7:
            raise RuntimeError("Cash-only execution violated the cash constraint")


@dataclass
class Market:
    opens: pd.DataFrame
    closes: pd.DataFrame
    features: pd.DataFrame
    symbols: dict[int, str]

    def __post_init__(self):
        if not self.opens.index.equals(self.closes.index) or not self.opens.columns.equals(self.closes.columns):
            raise ValueError("Open/close axes must match")
        if not self.opens.index.is_unique or not self.opens.index.is_monotonic_increasing:
            raise ValueError("Market sessions must be unique and ascending")
        values = np.concatenate([self.opens.to_numpy(), self.closes.to_numpy()])
        if not np.isfinite(values).all() or (values <= 0).any():
            raise ValueError("This public adapter requires complete positive bars; missing bars cannot be fabricated")
        if self.features.duplicated(["date", "sid"]).any():
            raise ValueError("Duplicate feature rows")


def load_market(folder: Path, panel: pd.DataFrame) -> Market:
    verify(folder)
    first = pd.Timestamp(calendar.prev_session(pd.Timestamp(FIRST).date()))
    sessions = pd.DatetimeIndex(calendar.sessions_between(first.date(), pd.Timestamp(LAST).date()))
    opens, closes = {}, {}
    for sid, symbol in enumerate(SYMBOLS, start=1):
        raw = pd.read_csv(folder / "raw" / "price" / "raw" / f"{symbol}.csv", parse_dates=["Date"]).set_index("Date")
        raw = raw.reindex(sessions)
        adjustment = raw["Adj Close"] / raw["Close"]
        opens[sid], closes[sid] = raw["Open"] * adjustment, raw["Adj Close"]
    return Market(pd.DataFrame(opens, index=sessions), pd.DataFrame(closes, index=sessions), panel,
                  {i + 1: symbol for i, symbol in enumerate(SYMBOLS)})


class _MarketPortal:
    """Execution-only view, analogous to Engine.market_portal; never an agent input."""

    def __init__(self, ctx):
        self.ctx = ctx

    def prices(self, sids, fields, first, last, adjust="raw"):
        rows = []
        for day in self.ctx.market.opens.loc[pd.Timestamp(first):pd.Timestamp(last)].index:
            for sid in sids:
                rows.append({"sid": sid, "date": day, **{
                    field: float((self.ctx.market.opens if field == "open" else self.ctx.market.closes).loc[day, sid])
                    for field in fields}})
        return pd.DataFrame(rows, columns=["sid", "date", *fields]).set_index(["sid", "date"])

    def session_offset(self, day, n):
        current = pd.Timestamp(day)
        position = self.ctx.market.opens.index.get_loc(current) + n
        if position < 0 or position >= len(self.ctx.market.opens):
            raise ValueError("Execution session outside available market data")
        return self.ctx.market.opens.index[position].date()

    def table(self, name, columns, *args):
        if name not in ("splits", "dividends"):
            raise ValueError("Public adapter exposes only its empty corporate-action ledger")
        return pd.DataFrame(columns=columns)


class _Context:
    def __init__(self, market: Market, costs: Costs):
        self.market = market
        self.symbols = {sid: Symbol(sid, name) for sid, name in market.symbols.items()}
        self.securities = {symbol: SimpleNamespace(fee_model=ProportionalCommission(costs.commission_bps),
                           slippage_model=ConstantSlippageModel(costs.slippage_bps / 10_000)) for symbol in self.symbols.values()}
        self.algo_time = datetime.min
        self.closed = False
        self.events, self.logs = [], []

    @property
    def utc_time(self):
        return self.algo_time.replace(tzinfo=NY).astimezone(UTC).replace(tzinfo=None)

    def symbol(self, ticker):
        return next(symbol for symbol in self.symbols.values() if symbol.value == ticker)

    def security_of(self, symbol):
        return self.securities[symbol]

    def market_portal(self, day):
        return _MarketPortal(self)

    def last_bar(self, symbol):
        day = pd.Timestamp(self.algo_time.date())
        if not self.closed:
            day = pd.Timestamp(calendar.prev_session(day.date()))
        return {"close": float(self.market.closes.loc[day, symbol.id.sid])}

    def log(self, level, message):
        self.logs.append((level, message))

    def order_event(self, event):
        self.events.append(event)


class TradingEnv:
    """One step: pre-open observation -> allocation -> open fills -> close reward.

    Reward is log(close equity / previous close equity), after commissions and
    slippage. It includes overnight returns on positions chosen earlier. The last
    session is reserved for liquidation at the open, so exit costs are included.
    No current open/close or future returns appear in observations. Target weights
    are long-only, <=45% per stock and <=90% gross; None means keep shares.
    """

    def __init__(self, market: Market, columns, first, last, *, costs=DEFAULT_COSTS, initial_cash=100_000.0,
                 transform=None, max_weight=0.45, max_gross=0.9):
        self.market, self.columns, self.costs = market, tuple(columns), costs
        self.sids = list(market.opens.columns)
        self.dates = market.opens.loc[pd.Timestamp(first):pd.Timestamp(last)].index
        if len(self.dates) < 2 or self.dates[0] == market.opens.index[0]:
            raise ValueError("Episode needs at least two sessions and an earlier close for sizing")
        if not math.isfinite(initial_cash) or initial_cash <= 0:
            raise ValueError("initial_cash must be finite and positive")
        if not 0 < max_weight <= max_gross <= 1:
            raise ValueError("Invalid long-only allocation limits")
        self.initial_cash, self.max_weight, self.max_gross = initial_cash, max_weight, max_gross
        source = market.features.set_index(["date", "sid"])
        self.inputs = []
        for day in self.dates:
            matrix = source.loc[day].reindex(self.sids)[list(columns)]
            values = transform(matrix) if transform else matrix.fillna(0).to_numpy(dtype=float)
            if not np.isfinite(values).all():
                raise ValueError("Nonfinite observation inputs")
            self.inputs.append(np.asarray(values).reshape(-1))
        self.observation_size = len(self.inputs[0]) + len(self.sids) + 1
        self.reset()

    def reset(self):
        self.position = 0
        self.ctx = _Context(self.market, self.costs)
        self.broker = CashBroker(self.ctx, self.initial_cash)
        self.equity = self.initial_cash
        self.actions = []
        self._clock()
        return self.observation()

    @property
    def done(self):
        return self.position >= len(self.dates)

    @property
    def last_step(self):
        return self.position == len(self.dates) - 1

    @property
    def decision_due(self):
        return not self.last_step

    @property
    def day(self):
        if self.done:
            raise RuntimeError("Episode is finished")
        return self.dates[self.position]

    def _clock(self):
        self.ctx.algo_time = datetime.combine(self.day.date(), time(9, 0))
        self.ctx.closed = False

    def observation(self):
        if self.done:
            return np.zeros(self.observation_size)
        value = self.broker.portfolio.total_portfolio_value
        weights = [self.broker.portfolio[self.ctx.symbols[sid]].holdings_value / value for sid in self.sids]
        return np.concatenate([self.inputs[self.position], weights, [self.broker.cash / value]])

    def step(self, weights):
        if self.done:
            raise RuntimeError("Cannot step a finished episode")
        if weights is not None:
            weights = np.asarray(weights, dtype=float)
            if weights.shape != (len(self.sids),) or not np.isfinite(weights).all():
                raise ValueError("Allocation has the wrong shape or nonfinite values")
            if (weights < 0).any() or (weights > self.max_weight + 1e-12).any() or weights.sum() > self.max_gross + 1e-12:
                raise ValueError("Allocation exceeds long-only target limits")
        forced_exit = self.last_step
        if forced_exit:
            weights = np.zeros(len(self.sids))
        if weights is not None:
            for sid, weight in zip(self.sids, weights, strict=True):
                symbol = self.ctx.symbols[sid]
                quantity = self.broker.quantity_for(symbol, float(weight))
                if quantity:
                    self.broker.submit(symbol, quantity, tag="research target")
        day = self.day
        self.ctx.algo_time = datetime.combine(day.date(), time(9, 30))
        self.broker.market_open(day.date())
        self.ctx.algo_time = datetime.combine(day.date(), calendar.close_time(day.date()))
        self.ctx.closed = True
        self.broker.market_close(day.date())
        value = self.broker.days[-1].equity
        if value <= 0 or not math.isfinite(value):
            raise RuntimeError("Invalid account equity")
        reward = math.log(value / self.equity)
        self.equity = value
        self.actions.append({"date": day, "targets": None if weights is None else weights.tolist(), "forced_exit": forced_exit})
        self.position += 1
        if not self.done:
            self._clock()
        return self.observation(), reward, self.done, {"equity": value, "cash": self.broker.cash, "forced_exit": forced_exit}

    def results(self):
        equity = pd.Series([day.equity for day in self.broker.days], index=[day.day for day in self.broker.days])
        statistics, charts = summarize(equity, self.initial_cash, traded=self.broker.traded,
                                      fees=sum(fill.fee for fill in self.broker.fills), fills=len(self.broker.fills))
        return statistics, charts
