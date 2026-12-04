"""Trading: account, orders, fills, corporate actions (2026-11-26; the most-used part of QC's second layer). Names and usage follow QC's Python API:

    self.portfolio                     account: cash, total_portfolio_value, invested; portfolio[symbol] is one holding
    self.market_order(symbol, shares)  market order; market_on_open_order is the same (daily engine fills market orders at the open anyway)
    self.set_holdings(symbol, weight)  move to this fraction of total assets; also takes [PortfolioTarget(symbol, weight), ...]
    self.liquidate(symbol=None)        close out (no symbol: everything)
    self.transactions                  get_open_orders, cancel_open_orders, get_orders
    on_order_event(order_event)        called once per fill or cancellation
    security.set_fee_model / set_slippage_model, self.set_security_initializer(function)

**Fill rules** (backtest and later paper trading use the same ones):

- An order placed at time t fills at the first open (09:30) after t, at the open price. Orders placed before the open (universe selection at 00:00,
  scheduled events at 09:00) fill at that day's open; orders placed after the open (intraday scheduled events, on_data at the close, after the close) fill at the next trading day's open.
- The price is the unadjusted raw open, plus slippage (default 5 bps: buy higher, sell lower). Fees default to IB: 0.005 USD per share,
  minimum 1 USD, at most 1% of the trade value. An order with no open price that day (halted, delisted) is cancelled, with the reason given in the callback.
- At the open, corporate actions are handled first: splits (shares x ratio, cost / ratio), dividends (on the ex-date, cash is credited by shares held; shorts pay).
- The close is marked at the closing price. A held security with no price for 5 trading days in a row is treated as delisted and closed at its last close.
- Price guard: if the open differs from the previous close by 5x or more and there is no split record that day, the order is cancelled (reason in the log). Real data has such bad prices
  (in 2025 USDE jumped between 13 USD and 1 USD, apparently mixed up with a same-named stablecoin); without the guard the order would buy dozens of times the intended position at the wrong price.
- Cash can be negative (like borrowing, no interest). set_holdings sizes against 99.75% of total assets (QC's free_portfolio_value_percentage),
  leaving a margin for the gap between the open and the close price.

**Point in time**: fills and corporate actions use the DataPortal at the "close of that day" (the known_date of the open price, splits and dividends is that day),
so the algorithm can see the fill price in events after the open (in reality the open price is also known after the open). The algorithm's own data still ends at the previous close.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import IntEnum

from .symbol import Symbol

OPEN_TIME = time(9, 30)
FREE_PORTFOLIO_VALUE_PERCENTAGE = 0.0025
DELIST_AFTER = 5                      # a held security with no price for this many trading days in a row: treated as delisted
PRICE_BAND = 5.0                      # open differs from the previous close by this many times with no split that day: bad data, order cancelled


# -- Enums (values are the same as QC) --

class OrderType(IntEnum):
    MARKET = 0
    MARKET_ON_OPEN = 5


class OrderStatus(IntEnum):
    NEW = 0
    SUBMITTED = 1
    PARTIALLY_FILLED = 2
    FILLED = 3
    CANCELED = 5
    NONE = 6
    INVALID = 7


class OrderDirection(IntEnum):
    BUY = 0
    SELL = 1
    HOLD = 2


# -- Fees and slippage --

class InteractiveBrokersFeeModel:
    """IB's flat rate: 0.005 USD per share, minimum 1 USD, at most 1% of the trade value."""

    def get_order_fee(self, quantity: float, price: float) -> float:
        value = abs(quantity) * price
        return min(max(abs(quantity) * 0.005, 1.0), value * 0.01)


class ConstantFeeModel:
    """A fixed amount per trade (QC: ConstantFeeModel(fee)). ConstantFeeModel(0) means no fees."""

    def __init__(self, fee: float, currency: str = "USD"):
        self.fee = float(fee)

    def get_order_fee(self, quantity: float, price: float) -> float:
        return self.fee


class ConstantSlippageModel:
    """Proportional slippage (QC: ConstantSlippageModel(0.0005) = 5 bps). Buys fill a bit higher, sells a bit lower."""

    def __init__(self, slippage_percent: float):
        self.slippage_percent = float(slippage_percent)

    def get_slippage_approximation(self, price: float) -> float:
        return price * self.slippage_percent


class NullSlippageModel(ConstantSlippageModel):
    def __init__(self):
        super().__init__(0.0)


DEFAULT_SLIPPAGE = 0.0005


# -- Orders --

@dataclass
class Order:
    id: int
    symbol: Symbol
    quantity: float
    type: OrderType
    time: datetime                     # time of submission (the algorithm's clock)
    tag: str = ""
    status: OrderStatus = OrderStatus.SUBMITTED
    price: float = 0.0                 # fill price (includes slippage)
    fee: float = 0.0
    filled_on: date | None = None

    @property
    def direction(self) -> OrderDirection:
        return OrderDirection.BUY if self.quantity > 0 else OrderDirection.SELL

    @property
    def value(self) -> float:
        return self.quantity * self.price


@dataclass(frozen=True)
class OrderEvent:
    """What on_order_event receives."""
    order_id: int
    symbol: Symbol
    utc_time: datetime
    status: OrderStatus
    direction: OrderDirection
    fill_price: float
    fill_quantity: float
    order_fee: float
    message: str = ""

    @property
    def quantity(self) -> float:
        return self.fill_quantity

    @property
    def is_fill(self) -> bool:
        return self.status in (OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED)


class OrderTicket:
    """What market_order etc. return: use it to check the order's status or cancel it."""

    def __init__(self, order: Order, broker: Broker):
        self._order, self._broker = order, broker

    @property
    def order_id(self) -> int:
        return self._order.id

    @property
    def symbol(self) -> Symbol:
        return self._order.symbol

    @property
    def quantity(self) -> float:
        return self._order.quantity

    @property
    def status(self) -> OrderStatus:
        return self._order.status

    @property
    def quantity_filled(self) -> float:
        return self._order.quantity if self._order.status == OrderStatus.FILLED else 0.0

    @property
    def average_fill_price(self) -> float:
        return self._order.price

    @property
    def tag(self) -> str:
        return self._order.tag

    def cancel(self, tag: str = "") -> bool:
        return self._broker.cancel(self._order.id, tag or "canceled by the algorithm")

    def __repr__(self) -> str:
        return f"OrderTicket({self.order_id} {self.symbol.value} {self.quantity:+g} {self.status.name})"


@dataclass
class PortfolioTarget:
    """A target position for one security. quantity: in the framework (framework.py) it is **shares**; passed to set_holdings([...]) it is a **fraction of total assets**.
    Both uses are the same as in QC."""
    symbol: Symbol | str
    quantity: float
    tag: str = ""

    @staticmethod
    def percent(algorithm, symbol, percent: float, tag: str = "") -> PortfolioTarget | None:
        """Target of `percent` of total assets, converted to shares (at the latest visible close, leaving a 0.25% margin, rounded toward 0).
        Returns None when there is no price (QC does the same)."""
        sym = algorithm.symbol(symbol) if isinstance(symbol, str) else symbol
        price = algorithm.portfolio[sym].price
        if not math.isfinite(price) or price <= 0:
            return None
        value = algorithm.portfolio.total_portfolio_value * (1 - FREE_PORTFOLIO_VALUE_PERCENTAGE) * float(percent)
        return PortfolioTarget(sym, math.trunc(value / price), tag)


# -- Holdings and account --

class SecurityHolding:
    """Holding of one security: self.portfolio[symbol]."""

    def __init__(self, symbol: Symbol, broker: Broker):
        self.symbol = symbol
        self._broker = broker
        self.quantity = 0.0
        self.average_price = 0.0
        self.total_fees = 0.0
        self.realized_profit = 0.0     # profit from closing positions (excludes fees)

    @property
    def price(self) -> float:
        return self._broker.price_of(self.symbol)

    @property
    def invested(self) -> bool:
        return self.quantity != 0

    @property
    def is_long(self) -> bool:
        return self.quantity > 0

    @property
    def is_short(self) -> bool:
        return self.quantity < 0

    @property
    def absolute_quantity(self) -> float:
        return abs(self.quantity)

    @property
    def holdings_value(self) -> float:
        if not self.quantity:                     # check shares first: a closed-out security does not look up a price (the account keeps every security ever touched)
            return 0.0
        p = self.price
        return self.quantity * p if math.isfinite(p) else 0.0

    @property
    def absolute_holdings_value(self) -> float:
        return abs(self.holdings_value)

    @property
    def holdings_cost(self) -> float:
        return self.quantity * self.average_price

    @property
    def unrealized_profit(self) -> float:
        return self.holdings_value - self.holdings_cost if self.quantity else 0.0

    @property
    def unrealized_profit_percent(self) -> float:
        cost = abs(self.holdings_cost)
        return self.unrealized_profit / cost if cost else 0.0

    def _apply_fill(self, quantity: float, price: float, fee: float) -> None:
        """One fill changes the holding: adding updates the average cost, reducing records realized P&L, crossing zero recomputes from the new price."""
        q0, q = self.quantity, quantity
        self.total_fees += fee
        if q0 == 0 or (q0 > 0) == (q > 0):                          # opening, adding
            self.average_price = (q0 * self.average_price + q * price) / (q0 + q)
            self.quantity = q0 + q
            return
        closing = min(abs(q), abs(q0)) * (1 if q0 > 0 else -1)      # the part that is closed (with the original direction)
        self.realized_profit += closing * (price - self.average_price)
        self.quantity = q0 + q
        if self.quantity == 0:
            self.average_price = 0.0
        elif (self.quantity > 0) != (q0 > 0):                        # reversal: the remainder is priced at this fill
            self.average_price = price

    def __repr__(self) -> str:
        return f"SecurityHolding({self.symbol.value} {self.quantity:+g} @ {self.average_price:.4g})"


class SecurityPortfolioManager(dict):
    """self.portfolio: Symbol -> SecurityHolding. A security with no holding can also be fetched (quantity 0). Code strings also work as keys."""

    def __init__(self, broker: Broker):
        super().__init__()
        self._broker = broker

    def _key(self, key) -> Symbol:
        if isinstance(key, Symbol):
            return key
        if isinstance(key, str):
            return self._broker.symbol(key)
        raise KeyError(key)

    def __getitem__(self, key) -> SecurityHolding:
        k = self._key(key)
        h = dict.get(self, k)
        if h is None:
            h = SecurityHolding(k, self._broker)
            dict.__setitem__(self, k, h)
        return h

    def __contains__(self, key) -> bool:
        try:
            return dict.__contains__(self, self._key(key))
        except KeyError:
            return False

    def contains_key(self, key) -> bool:
        return key in self

    @property
    def cash(self) -> float:
        return self._broker.cash

    @property
    def total_holdings_value(self) -> float:
        return sum(h.holdings_value for h in self.values() if h.quantity)

    @property
    def total_absolute_holdings_cost(self) -> float:
        return sum(abs(h.holdings_cost) for h in self.values())

    @property
    def total_portfolio_value(self) -> float:
        return self.cash + self.total_holdings_value

    @property
    def total_unrealized_profit(self) -> float:
        return sum(h.unrealized_profit for h in self.values())

    @property
    def total_fees(self) -> float:
        return sum(h.total_fees for h in self.values())

    @property
    def total_profit(self) -> float:
        return sum(h.realized_profit for h in self.values())

    @property
    def invested(self) -> bool:
        return any(h.invested for h in self.values())

    @property
    def margin_remaining(self) -> float:
        return self.cash

    def holdings(self) -> dict[Symbol, SecurityHolding]:
        """Extension: the ones with a holding."""
        return {s: h for s, h in self.items() if h.invested}


class SecurityTransactionManager:
    """self.transactions."""

    def __init__(self, broker: Broker):
        self._broker = broker

    def get_open_orders(self, symbol=None) -> list[Order]:
        s = self._broker.symbol(symbol) if isinstance(symbol, str) else symbol
        return [o for o in self._broker.pending if s is None or o.symbol == s]

    def get_open_order_tickets(self, symbol=None) -> list[OrderTicket]:
        return [OrderTicket(o, self._broker) for o in self.get_open_orders(symbol)]

    def cancel_open_orders(self, symbol=None, tag: str = "") -> list[OrderTicket]:
        out = []
        for o in self.get_open_orders(symbol):
            self._broker.cancel(o.id, tag or "canceled by the algorithm")
            out.append(OrderTicket(o, self._broker))
        return out

    def get_orders(self, filter=None) -> list[Order]:
        orders = list(self._broker.orders.values())
        return [o for o in orders if filter(o)] if filter else orders

    def get_order_by_id(self, order_id: int) -> Order | None:
        return self._broker.orders.get(order_id)

    @property
    def orders_count(self) -> int:
        return len(self._broker.orders)


# -- Simulated broker --

@dataclass
class DayRecord:
    """The account after each trading day's close."""
    day: date
    cash: float
    holdings: float
    equity: float


@dataclass
class Fill:
    """Fill records (written to trades.csv in the run directory)."""
    day: date
    order_id: int
    symbol: str
    sid: int | None
    quantity: float
    price: float
    fee: float
    tag: str


class Broker:
    """The layer between the algorithm and the "market". ctx is the engine (loop.Engine): provides the clock, DataPortal, symbols, callbacks, log."""

    def __init__(self, ctx, cash: float = 100_000.0):
        self.ctx = ctx
        self.cash = float(cash)
        self.start_cash = float(cash)
        self.portfolio = SecurityPortfolioManager(self)
        self.transactions = SecurityTransactionManager(self)
        self.orders: dict[int, Order] = {}
        self.pending: list[Order] = []
        self.fills: list[Fill] = []
        self.days: list[DayRecord] = []
        self.dividends = 0.0
        self.traded = 0.0                         # total traded value (for turnover)
        self._next_id = 1
        self._missing: dict[Symbol, int] = {}     # days in a row a holding has had no price
        self._close: dict[int, float] = {}        # today's close (sid -> price), available only after the close

    # -- For holdings and the account --

    def symbol(self, ticker) -> Symbol:
        return self.ctx.symbol(ticker)

    def price_of(self, symbol: Symbol) -> float:
        sid = symbol.id.sid
        if sid is not None and sid in self._close:
            return self._close[sid]
        if sid is not None and hasattr(self.ctx, "prefetch_bars"):
            held = [h.symbol.id.sid for h in self.portfolio.values() if h.quantity]
            self.ctx.prefetch_bars([sid, *held])     # fetch all holdings in one query; later lookups use the cache
        bar = self.ctx.last_bar(symbol)
        return float("nan") if bar is None else bar["close"]

    def set_cash(self, cash: float) -> None:
        """set_cash in initialize: can only be changed before any fill."""
        if self.fills:
            raise RuntimeError("there are fills already; set_cash is no longer allowed")
        self.cash = self.start_cash = float(cash)

    # -- Placing orders --

    def submit(self, symbol: Symbol, quantity: float, order_type: OrderType = OrderType.MARKET, tag: str = "") -> OrderTicket:
        quantity = float(quantity)
        order = Order(self._next_id, symbol, quantity, order_type, self.ctx.algo_time, tag)
        self._next_id += 1
        self.orders[order.id] = order
        if quantity == 0 or not math.isfinite(quantity):
            order.status = OrderStatus.INVALID
            self._event(order, f"quantity is {quantity}; no order placed")
        elif symbol.id.sid is None:
            order.status = OrderStatus.INVALID
            self._event(order, f"cannot find {symbol.value}; no order placed")
        else:
            self.pending.append(order)
        return OrderTicket(order, self)

    def cancel(self, order_id: int, message: str) -> bool:
        o = self.orders.get(order_id)
        if o is None or o not in self.pending:
            return False
        self.pending.remove(o)
        o.status = OrderStatus.CANCELED
        self._event(o, message)
        return True

    def quantity_for(self, symbol: Symbol, target: float) -> float:
        """How many shares to buy or sell to reach `target` fraction of total assets (whole shares, rounded toward 0). Uses the latest visible price."""
        price = self.price_of(symbol)
        if not math.isfinite(price) or price <= 0:
            return 0.0
        value = self.portfolio.total_portfolio_value * (1 - FREE_PORTFOLIO_VALUE_PERCENTAGE) * float(target)
        want = math.trunc(value / price)
        pending = sum(o.quantity for o in self.pending if o.symbol == symbol)
        return want - self.portfolio[symbol].quantity - pending

    # -- Open: corporate actions, fills --

    def market_open(self, day: date) -> None:
        """The open of `day`. portal is the one at "close of day" (it can see day's open, splits and dividends)."""
        self._close = {}
        if not self.pending and not any(h.invested for h in self.portfolio.values()):
            return                                    # flat and no pending orders: do not touch data (algorithms that do not trade stay fast)
        portal = self.ctx.market_portal(day)
        self._corporate_actions(portal, day)
        if not self.pending:
            return
        due = [o for o in self.pending if o.time < datetime.combine(day, OPEN_TIME)]
        if not due:
            return
        sids = sorted({o.symbol.id.sid for o in due})
        px = portal.prices(sids, ("open",), first=day, last=day, adjust="raw")
        opens = {int(sid): float(r["open"]) for (sid, _), r in px.iterrows() if math.isfinite(r["open"])}
        prev_day = portal.session_offset(day, -1)
        prev = portal.prices(sids, ("close",), first=prev_day, last=prev_day, adjust="raw")
        closes = {int(sid): float(r["close"]) for (sid, _), r in prev.iterrows() if math.isfinite(r["close"])}
        split_today = set(portal.table("splits", ["sid"], "date = ? and sid in (select unnest(?::integer[]))",
                                       [day, sids])["sid"].astype(int))
        # sell first, then buy: proceeds arrive first (cash can be negative, so order only affects the intermediate state, not the result)
        for o in sorted(due, key=lambda o: (o.quantity > 0, o.id)):
            self.pending.remove(o)
            price = opens.get(o.symbol.id.sid)
            if price is None or price <= 0:
                o.status = OrderStatus.CANCELED
                self._event(o, f"no open price on {day} (halted or delisted); order canceled")
                continue
            before = closes.get(o.symbol.id.sid)
            if before and o.symbol.id.sid not in split_today and max(price / before, before / price) > PRICE_BAND:
                o.status = OrderStatus.CANCELED
                self._event(o, f"{day} open {price:g} is {max(price / before, before / price):.1f}x away from the previous close {before:g} "
                               "with no split that day: the data may be wrong; order canceled")
                continue
            self._fill(o, day, price)

    def _fill(self, o: Order, day: date, open_price: float) -> None:
        sec = self.ctx.security_of(o.symbol)
        slip = (sec.slippage_model if sec else ConstantSlippageModel(DEFAULT_SLIPPAGE)).get_slippage_approximation(open_price)
        price = open_price + slip if o.quantity > 0 else open_price - slip
        fee = (sec.fee_model if sec else InteractiveBrokersFeeModel()).get_order_fee(o.quantity, price)
        self.cash -= o.quantity * price + fee
        self.portfolio[o.symbol]._apply_fill(o.quantity, price, fee)
        self.traded += abs(o.quantity * price)
        o.status, o.price, o.fee, o.filled_on = OrderStatus.FILLED, price, fee, day
        self.fills.append(Fill(day, o.id, o.symbol.value, o.symbol.id.sid, o.quantity, price, fee, o.tag))
        self._event(o, "")

    def _corporate_actions(self, portal, day: date) -> None:
        held = {h.symbol.id.sid: h for h in self.portfolio.values() if h.invested and h.symbol.id.sid is not None}
        waiting = {o.symbol.id.sid for o in self.pending}
        sids = sorted(set(held) | waiting)
        if not sids:
            return
        splits = portal.table("splits", ["sid", "ratio"], "date = ? and sid in (select unnest(?::integer[]))", [day, sids])
        for r in splits.itertuples():
            ratio = float(r.ratio) if r.ratio and r.ratio > 0 else None
            if ratio is None:
                continue
            h = held.get(int(r.sid))
            if h is not None:
                h.quantity *= ratio
                h.average_price /= ratio
                self.ctx.log("LOG", f"Split: {h.symbol.value} 1 share becomes {ratio:g}; now {h.quantity:g} shares")
            for o in self.pending:                    # pending orders are also adjusted for the split (QC does this too)
                if o.symbol.id.sid == int(r.sid):
                    o.quantity = math.trunc(o.quantity * ratio)
        if not held:
            return
        divs = portal.table("dividends", ["sid", "amount"], "ex_date = ? and sid in (select unnest(?::integer[]))",
                            [day, sorted(held)])
        for r in divs.itertuples():
            got = held[int(r.sid)].quantity * float(r.amount)
            self.cash += got
            self.dividends += got

    # -- Close: mark to market, delistings --

    def market_close(self, day: date) -> None:
        held = [h for h in self.portfolio.values() if h.invested]
        if held:
            portal = self.ctx.market_portal(day)
            sids = [h.symbol.id.sid for h in held if h.symbol.id.sid is not None]
            px = portal.prices(sids, ("close",), first=day, last=day, adjust="raw")
            self._close = {int(sid): float(r["close"]) for (sid, _), r in px.iterrows() if math.isfinite(r["close"])}
            for h in held:
                if h.symbol.id.sid in self._close:
                    self._missing.pop(h.symbol, None)
                    continue
                n = self._missing[h.symbol] = self._missing.get(h.symbol, 0) + 1
                if n >= DELIST_AFTER:
                    self._delist(h, day)
        holdings = self.portfolio.total_holdings_value
        self.days.append(DayRecord(day, self.cash, holdings, self.cash + holdings))

    def _delist(self, h: SecurityHolding, day: date) -> None:
        last = self.ctx.last_bar(h.symbol)
        price = last["close"] if last else 0.0
        self.ctx.log("LOG", f"Delisted: {h.symbol.value} has had no price for {DELIST_AFTER} trading days in a row; selling "
                            f"{h.quantity:g} shares at the last close {price:g}")
        q = h.quantity
        self.cash += q * price
        h._apply_fill(-q, price, 0.0)
        self.fills.append(Fill(day, 0, h.symbol.value, h.symbol.id.sid, -q, price, 0.0, "delisting liquidation"))
        self._missing.pop(h.symbol, None)
        for o in [o for o in self.pending if o.symbol == h.symbol]:
            self.cancel(o.id, "delisted; order canceled")

    # -- Callbacks --

    def _event(self, o: Order, message: str) -> None:
        ev = OrderEvent(o.id, o.symbol, self.ctx.utc_time, o.status, o.direction,
                        o.price, o.quantity if o.status == OrderStatus.FILLED else 0.0, o.fee, message)
        if message and o.status in (OrderStatus.CANCELED, OrderStatus.INVALID):
            self.ctx.log("LOG", f"Order {o.id} ({o.symbol.value} {o.quantity:+g}): {message}")
        self.ctx.order_event(ev)
