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
- At the open, corporate actions are handled first: splits (shares x ratio rounded toward 0, the fraction paid in cash at the split-adjusted last close; cost / ratio), dividends (on the ex-date, cash is credited by shares held; shorts pay).
- The close is marked at the closing price, with a guard (below). A day whose price a reviewer judged wrong (the wrong_values table) is marked at the last
  accepted close and doesn't count as a missing day.
- Delisting (2026-12-03): a held security with no price after the last trading day of its `delistings` record is closed out on the first such day, at the
  last accepted close, with the usual fee and slippage. With no record (a halt, a gap) it is held at the last price, and closed out the same way only after
  HALT_LIMIT (60) trading days in a row with no price.
- Price guard at the open: if the open differs from the previous close by 5x or more and there is no split record that day, the order is cancelled (reason in the log). Real data has such bad prices
  (in 2025 USDE jumped between 13 USD and 1 USD, apparently mixed up with a same-named stablecoin); without the guard the order would buy dozens of times the intended position at the wrong price.
- Price guard at the close (2026-12-03): a close 5x or more away from the holding's last accepted close (split-adjusted) is held back: the holding is
  marked at the last accepted close instead, and the log says so. A close that stays outside the band for BAND_DAYS (3) closes in a row is taken as a
  real move and accepted. Without it a bad tick moves equity, the statistics and the risk rules (drawdown, take profit).
- Cash can be negative (like borrowing, no interest; the log says when it first goes below zero). Shorts pay no borrow fee. set_holdings sizes against 99.75% of total assets (QC's free_portfolio_value_percentage),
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
HALT_LIMIT = 60                       # a held security with no price this many trading days in a row and no delisting record: closed out
PRICE_BAND = 5.0                      # open differs from the previous close by this many times with no split that day: bad data, order cancelled
BAND_DAYS = 3                         # a close outside the band from the last accepted close is held back until it has stayed there this many closes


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
        self._mark: dict[int, float] = {}         # each holding's last accepted close (split-adjusted): the guard's reference
        self._kept: dict[int, float] = {}         # holdings whose last close was held back or missing: the price they are valued at
        self._outside: dict[int, int] = {}        # closes in a row outside the band, per holding
        self._said_negative = False

    # -- For holdings and the account --

    def symbol(self, ticker) -> Symbol:
        return self.ctx.symbol(ticker)

    def price_of(self, symbol: Symbol) -> float:
        sid = symbol.id.sid
        if sid is not None and sid in self._close:
            return self._close[sid]
        if sid is not None and sid in self._kept:     # its last close was held back or missing: not the raw last bar
            return self._kept[sid]
        if sid is not None and hasattr(self.ctx, "prefetch_bars") and not self.ctx.has_bar(sid):
            # a cache miss only: the account keeps every security ever touched, so scanning it on every lookup cost
            # ~28 s a year with ~600 holdings (2026-12-08)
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
        self._mark.setdefault(o.symbol.id.sid, open_price)    # a new holding's first reference: its open (already guarded)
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
            for ref in (self._mark, self._kept):
                if int(r.sid) in ref:
                    ref[int(r.sid)] /= ratio
            if h is not None:
                exact = h.quantity * ratio
                h.quantity = float(math.trunc(round(exact, 9)))    # whole shares; round first so 10 x 0.1 stays 1
                h.average_price /= ratio
                self.ctx.log("LOG", f"Split: {h.symbol.value} 1 share becomes {ratio:g}; now {h.quantity:g} shares")
                part = exact - h.quantity
                if abs(part) > 1e-9:                  # the fraction of a share is paid in cash (cash in lieu, as QC and brokers do)
                    sid = int(r.sid)
                    price = self._mark.get(sid) or self._kept.get(sid) or h.average_price
                    self.cash += part * price
                    self.ctx.log("LOG", f"Split: {h.symbol.value} {part:+.4g} share paid in cash at {price:.4f}")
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
            closes = {int(sid): float(r["close"]) for (sid, _), r in px.iterrows() if math.isfinite(r["close"])}
            self._close = {}
            judged = self._judged_wrong(portal, sids, day)
            ends = None
            for h in held:
                sid = h.symbol.id.sid
                ref = self._mark.get(sid)
                if sid in closes:
                    self._missing.pop(h.symbol, None)
                    self._close[sid] = self._guard(h, day, closes[sid], ref)
                    continue
                if ref is not None:                   # no close today: valued at the last accepted close until one comes
                    self._close[sid] = self._kept[sid] = ref
                if sid in judged:
                    continue                          # a reviewer blanked it: not a sign of delisting
                n = self._missing[h.symbol] = self._missing.get(h.symbol, 0) + 1
                if ends is None:
                    ends = portal.delistings([s for s in sids if s not in closes])
                last = ends.get(sid)
                if last is not None and last < day:
                    self._delist(h, day, f"its last trading day was {last}")
                elif n >= HALT_LIMIT:
                    self._delist(h, day, f"it has had no price for {n} trading days in a row and no delisting record")
            for sid in [s for s in self._mark if s not in sids]:
                self._mark.pop(sid, None)
                self._kept.pop(sid, None)
                self._outside.pop(sid, None)
        if self.cash < 0 and not self._said_negative:
            self._said_negative = True
            self.ctx.log("LOG", f"Cash went below zero on {day} ({self.cash:,.2f}): it is borrowed at no interest in this "
                                "simulation")
        holdings = self.portfolio.total_holdings_value
        self.days.append(DayRecord(day, self.cash, holdings, self.cash + holdings))

    def _guard(self, h: SecurityHolding, day: date, close: float, ref: float | None) -> float:
        """The price a holding is marked at: its close, unless the close is PRICE_BAND times away from the last accepted
        close; then the last accepted close, until the new level has held for BAND_DAYS closes."""
        sid = h.symbol.id.sid
        if ref and close > 0 and max(close / ref, ref / close) > PRICE_BAND:
            n = self._outside[sid] = self._outside.get(sid, 0) + 1
            if n < BAND_DAYS:
                self._kept[sid] = ref
                self.ctx.log("LOG", f"{day} close of {h.symbol.value} {close:g} is {max(close / ref, ref / close):.1f}x away "
                                    f"from its last accepted close {ref:g}: the data may be wrong; marked at {ref:g}")
                return ref
            self.ctx.log("LOG", f"{h.symbol.value} has closed {n} days in a row away from {ref:g}; taking {close:g} as a "
                                "real move")
        self._outside.pop(sid, None)
        self._kept.pop(sid, None)
        self._mark[sid] = close
        return close

    @staticmethod
    def _judged_wrong(portal, sids: list[int], day: date) -> set[int]:
        """Holdings whose price on `day` a reviewer judged wrong (blank in every read)."""
        if portal.reviews is None:
            return set()
        import pandas as pd  # lazy: loads pandas
        v = portal.reviews.verdicts("price")
        v = v[(v["verdict"] == "wrong") & (v["date"] == pd.Timestamp(day)) & v["sid"].isin(sids)]
        return set(v["sid"].astype(int))

    def _delist(self, h: SecurityHolding, day: date, why: str) -> None:
        """Close out a holding that no longer trades: at its last accepted close, with the usual fee and slippage."""
        sid = h.symbol.id.sid
        last = self._mark.get(sid)
        if last is None:
            bar = self.ctx.last_bar(h.symbol)
            last = bar["close"] if bar else 0.0
        q = h.quantity
        sec = self.ctx.security_of(h.symbol)
        slip = (sec.slippage_model if sec else ConstantSlippageModel(DEFAULT_SLIPPAGE)).get_slippage_approximation(last) if last else 0.0
        price = max(last - slip, 0.0) if q > 0 else last + slip
        fee = (sec.fee_model if sec else InteractiveBrokersFeeModel()).get_order_fee(-q, price) if price else 0.0
        self.ctx.log("LOG", f"Delisted: {h.symbol.value}: {why}; selling {q:g} shares at the last close {last:g}")
        self.cash += q * price - fee
        h._apply_fill(-q, price, fee)
        self.traded += abs(q * price)
        self.fills.append(Fill(day, 0, h.symbol.value, sid, -q, price, fee, "delisting liquidation"))
        self._missing.pop(h.symbol, None)
        self._close[sid] = price
        for ref in (self._mark, self._kept, self._outside):
            ref.pop(sid, None)
        for o in [o for o in self.pending if o.symbol == h.symbol]:
            self.cancel(o.id, "delisted; order canceled")

    # -- Callbacks --

    def _event(self, o: Order, message: str) -> None:
        ev = OrderEvent(o.id, o.symbol, self.ctx.utc_time, o.status, o.direction,
                        o.price, o.quantity if o.status == OrderStatus.FILLED else 0.0, o.fee, message)
        if message and o.status in (OrderStatus.CANCELED, OrderStatus.INVALID):
            self.ctx.log("LOG", f"Order {o.id} ({o.symbol.value} {o.quantity:+g}): {message}")
        self.ctx.order_event(ev)
