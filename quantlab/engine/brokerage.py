"""Trading: account, orders, fills, corporate actions (2026-11-26):

    self.portfolio                     account: cash, total_portfolio_value, invested; portfolio[symbol] is one holding
    self.market_order(symbol, shares)  market order; market_on_open_order is the same (daily engine fills market orders at the open anyway)
    self.set_holdings(symbol, weight)  move to this fraction of total assets; also takes [PortfolioTarget(symbol, weight), ...]
    self.liquidate(symbol=None)        close out (no symbol: everything)
    self.transactions                  get_open_orders, cancel_open_orders, get_orders
    on_order_event(order_event)        called once per fill or cancellation
    security.set_fee_model / set_slippage_model, self.set_security_initializer(function)
    self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)   borrow and short (default: a cash account)

**Fill rules** (backtest and later paper trading use the same ones):

- An order placed at time t fills at the first open (09:30) after t, at the open price. Orders placed before the open (universe selection at 00:00,
  scheduled events at 09:00) fill at that day's open; orders placed after the open (intraday scheduled events, on_data at the close, after the close) fill at the next trading day's open.
- The price is the unadjusted raw open, plus slippage (default 5 bps: buy higher, sell lower). Fees default to IB: 0.005 USD per share,
  minimum 1 USD, at most 1% of the trade value. An order with no open price that day (halted, delisted) is cancelled, with the reason given in the callback.
- At the open, corporate actions are handled first: splits (shares x ratio rounded toward 0, the fraction paid in cash at the split-adjusted last close; cost / ratio), dividends (on the ex-date, cash is credited by shares held; shorts pay).
- Dividend guard (2026-12-18): a dividend at or above the holding's last accepted close (split-adjusted) is not paid, and the log says so. A real dividend
  is always below the price before its ex-date; FMP has WHLR paying $340 a share in 2017 on an $11 stock, which cost a short of 2,403 shares $817,020.
  Since then the data flags such a dividend and leaves it out (quantlab/data/quality.py, settle.py): DataPortal.rows_on doesn't return it, so it
  never reaches this guard; the guard stays for data that wasn't swept.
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
- Warm-up (set_warm_up, 2026-12-20, as in QC): while the engine warms up on the days before the start, the broker neither opens nor closes,
  and every order is refused: status INVALID, order id 0, WARM_UP_REFUSED in the order event, one line in the log, not kept among the orders.
  So is every cancel the algorithm asks for (liquidate, a ticket, cancel_open_orders): a live session that resumes an account
  replays, as warm-up, a morning whose orders are already in the account, and must not touch them.
- set_holdings sizes against 99.75% of total assets (free_portfolio_value_percentage), leaving a margin for the gap between the open
  and the close price.

**Account** (2026-12-08, #401; Allen's decision: the default is no borrowing; a margin account is chosen explicitly):

- **Cash account** (the default, AccountType.CASH): no borrowing and no shorts. An order is checked when it is placed, against buying
  power: a buy whose estimated cost (shares x the last close, plus slippage and the fee) is more than the cash left after the orders already
  waiting (their sales add, their buys take) is rejected, status INVALID, "insufficient buying power" in the order event and the log.
  A sell that would leave a short position is rejected the same way. set_holdings and PortfolioTarget.percent stay inside the cash by construction.
- At the open the real price can be higher than the close the order was checked at: sells fill first, then buys; a buy that no longer fits
  in the cash is cut to the whole shares the cash can pay for (fee and slippage included), and cancelled if that is none. The event and the log
  say so. Cash never goes below zero by trading in a cash account.
- **Margin account** (opt-in: set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)): holdings up to `leverage`
  times equity (sum of |value| / leverage of each holding <= equity; MARGIN_LEVERAGE = 2, per stock add_equity(..., leverage=) or
  security.set_leverage). An order that would go past it is rejected the same way; orders that reduce a position always pass. Shorts are
  allowed.
- **Interest on cash** (2026-12-18): at each close, on the previous close's balance, for the calendar days since (/360, as brokers count),
  at the rate known at that previous close. The benchmark (BM) is the 1-month Treasury yield (treasury_daily, DataPortal.treasury_yield).
  Negative cash in a margin account pays BM + DEBIT_SPREAD (1.5%): the Margin Interest statistic. Positive cash, in either account and
  short-sale proceeds included, earns max(BM - CREDIT_SPREAD (0.5%), 0): the Interest Earned statistic. With no benchmark known (no
  table, or a day before its first row), negative cash pays MARGIN_INTEREST_RATE (6%) and positive cash earns nothing, as before.
  Not modelled: IBKR's tiers (lower spreads on large balances, nothing on the first $10,000 of cash).
- **Borrow fee** (2026-12-17): a short pays for the shares it borrows, SHORT_BORROW_RATE a year by default, per stock
  security.set_borrow_rate (a hard-to-borrow stock costs far more). Charged at each close on the shorts held at the previous close, at that
  close's value (|shares| x price) and rate, for each calendar day since (a weekend counts 3), over a 360-day year, like the interest above.
  A short opened and covered at the same open pays nothing; the night after the last day is not charged. It shows as the Borrow Fees statistic.
- **Profit by side** (2026-12-18): each close splits the day's profit into the long side, the short side and interest on cash, and the
  three add up to the change in equity to the cent. A side's profit is the change in its value (the longs' value, or the shorts' negative
  value) plus the cash it brought in or paid that day: fills (price x shares and the fee), dividends (a short pays them), cash in lieu of a
  fraction of a share at a split, a delisting sale, and for the short side the borrow fee. A fill that takes a position across zero (long
  to short, or back) is split: the shares that close the old position count on its side, the rest on the new one, the fee shared by
  shares. Interest earned on cash less margin interest is the third part, on no side. DayRecord.long_pnl, short_pnl and interest_pnl add them up.
- **Maintenance margin and margin calls** (2026-12-18): a margin account must keep equity >= the maintenance margin, the sum over
  holdings of |value| x rate: MAINTENANCE_MARGIN_LONG (25%) for a long, MAINTENANCE_MARGIN_SHORT (30%) for a short (IBKR's Reg T
  levels), per stock security.set_maintenance_margin. Checked at each close, after the borrow fee, as the last thing of the day:
  - margin left (equity - maintenance) below MARGIN_CALL_WARNING (5%) of equity: on_margin_call_warning() is called, nothing is sold;
  - equity below the maintenance margin (equal is fine): a margin call. Orders waiting that would add to a position are canceled, and
    market orders (tag "margin call") are made to bring the maintenance margin down to (1 - MARGIN_CALL_BUFFER) = 90% of equity:
    the holding with the worst unrealized profit first, as few whole shares as that needs, then the next. on_margin_call(requests)
    may change the list ([SubmitOrderRequest(symbol, quantity, tag)]); what it returns is placed. The orders fill at the next open
    like any other, so a gap overnight can make things worse, and the next close checks again. Equity at or below zero sells everything.
  A cash account never borrows, so it is never called. It shows as the Margin Calls statistic.
- An account that already has negative cash (a paper account from before these rules) is not stopped: its buys are rejected until sales bring
  the cash back above zero, and a cash account charges no interest on it.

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
WARM_UP_REFUSED = "This operation is not allowed during warm up: the order was not placed"   # QC's words
BAND_DAYS = 3                         # a close outside the band from the last accepted close is held back until it has stayed there this many closes
MARGIN_LEVERAGE = 2.0                 # a margin account's default leverage (Reg T for US equities)
MARGIN_INTEREST_RATE = 0.06           # a year, on negative cash in a margin account when no benchmark rate is known (no treasury_daily)
DEBIT_SPREAD = 0.015                  # negative cash in a margin account pays the benchmark (1-month Treasury yield) plus this (IBKR Pro: BM + 1.5%)
CREDIT_SPREAD = 0.005                 # positive cash earns the benchmark less this, never below 0 (IBKR Pro: BM - 0.5%)
INTEREST_DAYS = 360                   # interest is counted per calendar day over a 360-day year, as brokers do
MAINTENANCE_MARGIN_LONG = 0.25       # a margin account's maintenance margin on a long: |value| x this (Reg T / FINRA, IBKR)
MAINTENANCE_MARGIN_SHORT = 0.30      # ... and on a short (IBKR)
MARGIN_CALL_WARNING = 0.05           # on_margin_call_warning when equity - maintenance margin is less than this share of equity
MARGIN_CALL_BUFFER = 0.10            # a margin call sells until the maintenance margin is at most (1 - this) x equity
SHORT_BORROW_RATE = 0.005             # a year, on the value of the shares a short borrows: roughly what an easy-to-borrow US stock costs
                                      # at IBKR (general collateral); a hard-to-borrow one can cost tens of percent: security.set_borrow_rate


# -- Enums --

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


class AccountType(IntEnum):
    MARGIN = 0
    CASH = 1


class BrokerageName(IntEnum):
    """The brokerages set_brokerage_model accepts. All of them fill and charge by this file's rules (IB's fees by default)."""
    DEFAULT = 0
    QUANT_CONNECT_BROKERAGE = 0
    INTERACTIVE_BROKERS_BROKERAGE = 1


# -- Fees and slippage --

class InteractiveBrokersFeeModel:
    """IB's flat rate: 0.005 USD per share, minimum 1 USD, at most 1% of the trade value."""

    def get_order_fee(self, quantity: float, price: float) -> float:
        value = abs(quantity) * price
        return min(max(abs(quantity) * 0.005, 1.0), value * 0.01)


class ConstantFeeModel:
    """A fixed amount per trade. ConstantFeeModel(0) means no fees."""

    def __init__(self, fee: float, currency: str = "USD"):
        self.fee = float(fee)

    def get_order_fee(self, quantity: float, price: float) -> float:
        return self.fee


class ConstantSlippageModel:
    """Proportional slippage (ConstantSlippageModel(0.0005) = 5 bps). Buys fill a bit higher, sells a bit lower."""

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
    reserved: float = 0.0              # while it waits: its estimated cash change (sales +, buys -), counted when later orders are checked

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
        return self._broker.cancel_by_algorithm(self._order.id, tag or "canceled by the algorithm")

    def __repr__(self) -> str:
        return f"OrderTicket({self.order_id} {self.symbol.value} {self.quantity:+g} {self.status.name})"


@dataclass
class PortfolioTarget:
    """A target position for one security. quantity: in the framework (framework.py) it is **shares**; passed to set_holdings([...]) it is a **fraction of total assets**.
    """
    symbol: Symbol | str
    quantity: float
    tag: str = ""

    @staticmethod
    def percent(algorithm, symbol, percent: float, tag: str = "") -> PortfolioTarget | None:
        """Target of `percent` of total assets, converted to shares (at the latest visible close, leaving a 0.25% margin, rounded toward 0).
        Returns None when there is no price."""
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
        """Buying power left: a cash account's cash after the orders waiting; a margin account's equity less the margin its
        holdings and waiting orders use."""
        return self._broker.buying_power()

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
            if self._broker.cancel_by_algorithm(o.id, tag or "canceled by the algorithm"):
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
    """The account after each trading day's close. holdings = long + short (short is negative)."""
    day: date
    cash: float
    holdings: float
    equity: float
    long: float = 0.0
    short: float = 0.0
    long_pnl: float = 0.0             # the long side's profit since the start, after this close (see "Profit by side")
    short_pnl: float = 0.0            # the short side's
    interest_pnl: float = 0.0         # interest earned on cash less margin interest, since the start


@dataclass
class SubmitOrderRequest:
    """An order a margin call will place: a market order of `quantity` shares (negative sells) of `symbol`. on_margin_call(requests)
    gets a list of them and returns the list to place."""
    symbol: Symbol
    quantity: float
    tag: str = "margin call"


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
        self.pending: list[Order] = []            # changed only through _wait / _unwait, which keep the two totals below
        self._waiting: dict[Symbol, float] = {}   # shares per security in the orders waiting
        self._reserved = 0.0                      # sum of the orders waiting's estimated cash change (Order.reserved)
        self._orders_of: dict[Symbol, int] = {}  # how many orders wait per security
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
        self.account_type = AccountType.CASH
        self.brokerage_name = BrokerageName.DEFAULT
        self.interest = 0.0                       # margin interest paid so far
        self.interest_earned = 0.0                # interest earned on positive cash so far
        # (day, cash, benchmark rate known then or None) at the previous close: the next close's interest is counted on it
        self._last_close: tuple[date, float, float | None] | None = None
        self.borrow_fees = 0.0                    # borrow fees paid on shorts so far
        self.side_pnl = {"long": 0.0, "short": 0.0}    # each side's profit since the start (module docstring, "Profit by side")
        self._side_flow = {"long": 0.0, "short": 0.0}  # the cash each side brought in (+) or paid (-) since the previous close
        self._side_value = (0.0, 0.0)                  # (longs' value, shorts' value, negative) at the previous close
        self._borrow_per_year = 0.0               # what the shorts held at the previous close cost a year (value x rate, summed)
        self._said_borrow = False
        self.margin_calls = 0                     # margin calls so far
        self._said_warning = False
        self._margin_cache: tuple | None = None   # (algorithm time, fills so far, margin the holdings use): holdings change only at fills
        self._said_leverage = False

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

    def set_account(self, brokerage: BrokerageName, account_type: AccountType) -> None:
        """set_brokerage_model in initialize: can only be changed before any fill."""
        if self.fills:
            raise RuntimeError("there are fills already; set_brokerage_model is no longer allowed")
        self.brokerage_name, self.account_type = BrokerageName(brokerage), AccountType(account_type)

    def leverage_of(self, symbol: Symbol) -> float:
        """How many times its value a holding may be bought for: 1 in a cash account; in a margin account the security's leverage
        (add_equity(..., leverage=), security.set_leverage) or MARGIN_LEVERAGE."""
        if self.account_type == AccountType.CASH:
            return 1.0
        sec = self.ctx.security_of(symbol)
        lev = getattr(sec, "leverage", None) if sec else None
        return float(lev) if lev and lev > 0 else MARGIN_LEVERAGE

    def maintenance_of(self, h: SecurityHolding) -> float:
        """The maintenance margin rate of a holding: security.set_maintenance_margin, or the long / short default."""
        rate = getattr(self.ctx.security_of(h.symbol), "maintenance_margin", None)
        if rate is not None:
            return float(rate)
        return MAINTENANCE_MARGIN_LONG if h.quantity > 0 else MAINTENANCE_MARGIN_SHORT

    def maintenance_margin(self) -> float:
        """What a margin account must keep as equity: the sum over holdings of |value| x maintenance rate."""
        return sum(abs(h.holdings_value) * self.maintenance_of(h) for h in self.portfolio.values() if h.quantity)

    def borrow_rate_of(self, symbol: Symbol) -> float:
        """The yearly borrow fee of shorting this security: security.set_borrow_rate, or SHORT_BORROW_RATE."""
        rate = getattr(self.ctx.security_of(symbol), "borrow_rate", None)
        return SHORT_BORROW_RATE if rate is None else float(rate)

    def buying_power(self) -> float:
        if self.account_type == AccountType.CASH:
            return self.cash + self._reserved
        return self.portfolio.total_portfolio_value - self._margin_used(self._after_pending())

    def set_cash(self, cash: float) -> None:
        """set_cash in initialize: can only be changed before any fill."""
        if self.fills:
            raise RuntimeError("there are fills already; set_cash is no longer allowed")
        self.cash = self.start_cash = float(cash)

    # -- Placing orders --

    def submit(self, symbol: Symbol, quantity: float, order_type: OrderType = OrderType.MARKET, tag: str = "") -> OrderTicket:
        quantity = float(quantity)
        if getattr(self.ctx, "warming_up", False):
            # as in QC: no orders while warm-up replays the days before the start. Id 0 and not kept among the orders (ids go
            # on unbroken from one live run to the next), and said once in the log
            order = Order(0, symbol, quantity, order_type, self.ctx.algo_time, tag, status=OrderStatus.INVALID)
            self.ctx.warm_up_order_refused()
            self._event(order, WARM_UP_REFUSED, quiet=True)
            return OrderTicket(order, self)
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
            why = self._rejection(order)
            if why:
                order.status = OrderStatus.INVALID
                self._event(order, why)
            else:
                order.reserved = self._estimate(symbol, quantity)
                self._wait(order)
        return OrderTicket(order, self)

    def _wait(self, o: Order) -> None:
        self.pending.append(o)
        self._waiting[o.symbol] = self._waiting.get(o.symbol, 0.0) + o.quantity
        self._orders_of[o.symbol] = self._orders_of.get(o.symbol, 0) + 1
        self._reserved += o.reserved

    def _unwait(self, o: Order) -> None:
        self.pending.remove(o)
        n = self._orders_of.pop(o.symbol) - 1
        left = self._waiting.pop(o.symbol) - o.quantity
        if n:
            self._orders_of[o.symbol], self._waiting[o.symbol] = n, left
        self._reserved = self._reserved - o.reserved if self.pending else 0.0     # back to exactly 0 when nothing waits
        o.reserved = 0.0

    # -- Buying power: checked when an order is placed, at the last close (the open is not known yet) --

    def _estimate(self, symbol: Symbol, quantity: float) -> float:
        """The cash an order is expected to move at the last close, with slippage and the fee: buys negative. 0 when there is no price."""
        price = self.price_of(symbol)
        if not math.isfinite(price) or price <= 0:
            return 0.0
        sec = self.ctx.security_of(symbol)
        slip = (sec.slippage_model if sec else ConstantSlippageModel(DEFAULT_SLIPPAGE)).get_slippage_approximation(price)
        price = price + slip if quantity > 0 else price - slip
        fee = (sec.fee_model if sec else InteractiveBrokersFeeModel()).get_order_fee(quantity, price)
        return -quantity * price - fee

    def _after_pending(self) -> dict[Symbol, float]:
        """Shares per security once the orders waiting fill, for the securities they touch."""
        return {sym: self.portfolio[sym].quantity + q for sym, q in self._waiting.items()}

    def _margin_used(self, changed: dict[Symbol, float]) -> float:
        """Sum of |value| / leverage over the holdings, with `changed` (security -> shares) in place of what is held now."""
        key = (self.ctx.algo_time, len(self.fills))
        if self._margin_cache is None or self._margin_cache[:2] != key:
            used = sum(abs(h.holdings_value) / self.leverage_of(h.symbol) for h in self.portfolio.values() if h.quantity)
            self._margin_cache = (*key, used)
        used = self._margin_cache[2]
        for sym, q in changed.items():
            p = self.price_of(sym)
            if math.isfinite(p) and p > 0:
                used += (abs(q) - abs(self.portfolio[sym].quantity)) * p / self.leverage_of(sym)
        return used

    def _rejection(self, o: Order) -> str | None:
        """Why an order cannot be placed ("insufficient buying power"), or None. Orders with no price yet pass: the open decides."""
        before = self.portfolio[o.symbol].quantity + self._waiting.get(o.symbol, 0.0)
        new = before + o.quantity
        cash_account = self.account_type == AccountType.CASH
        if cash_account and new < 0 and o.quantity < 0:   # a buy that shrinks a short the account came with (a broker's) passes
            return (f"a cash account cannot sell short (it would hold {new:g} shares of {o.symbol.value} after the orders waiting); "
                    "use set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN) to short")
        if abs(new) <= abs(before) and new * before >= 0:
            return None                                   # it reduces a position (to zero included): always allowed
        price = self.price_of(o.symbol)
        if not math.isfinite(price) or price <= 0:
            return None
        cost = self._estimate(o.symbol, o.quantity)
        if cash_account:
            sec = self.ctx.security_of(o.symbol)
            if not self._said_leverage and sec is not None and (getattr(sec, "leverage", None) or 1) > 1:
                self._said_leverage = True
                self.ctx.log("LOG", f"{o.symbol.value} has leverage {sec.leverage:g}, but leverage counts only in a margin account: "
                                    "set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)")
            free = self.cash + self._reserved
            if free + cost >= 0:
                return None
            return (f"insufficient buying power: the order needs about ${-cost:,.2f} (at the last close, with slippage and the fee) "
                    f"and the cash account has ${free:,.2f} after the orders waiting; a cash account does not borrow")
        after = self._after_pending()
        after[o.symbol] = new
        used = self._margin_used(after)
        equity = self.portfolio.total_portfolio_value + min(cost + o.quantity * price, 0.0)       # less this order's fee and slippage
        if used <= equity:
            return None
        return (f"insufficient buying power: with this order the holdings would use ${used:,.2f} of margin and the equity is "
                f"${equity:,.2f} (leverage {self.leverage_of(o.symbol):g})")

    def cancel_by_algorithm(self, order_id: int, message: str) -> bool:
        """A cancel the algorithm asks for (a ticket, cancel_open_orders, liquidate). Refused while warming up, as orders are:
        warm-up replays a morning whose orders are already in the account (a live session that resumes), and must not touch them."""
        if getattr(self.ctx, "warming_up", False):
            if order_id in self.orders and self.orders[order_id] in self.pending:
                self.ctx.warm_up_order_refused()
            return False
        return self.cancel(order_id, message)

    def cancel(self, order_id: int, message: str) -> bool:
        o = self.orders.get(order_id)
        if o is None or o not in self.pending:
            return False
        self._unwait(o)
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
        return want - self.portfolio[symbol].quantity - self._waiting.get(symbol, 0.0)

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
        px = portal.prices_on(sids, day, ("open",))
        opens = {int(sid): float(r["open"]) for (sid, _), r in px.iterrows() if math.isfinite(r["open"])}
        prev_day = portal.session_offset(day, -1)
        prev = portal.prices_on(sids, prev_day, ("close",))
        closes = {int(sid): float(r["close"]) for (sid, _), r in prev.iterrows() if math.isfinite(r["close"])}
        split_today = set(portal.rows_on("splits", day, sids, ["sid"])["sid"].astype(int))
        # sell first, then buy: the proceeds are in the cash before a cash account's buys are checked against it
        for o in sorted(due, key=lambda o: (o.quantity > 0, o.id)):
            self._unwait(o)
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
        fee_model = sec.fee_model if sec else InteractiveBrokersFeeModel()
        fee = fee_model.get_order_fee(o.quantity, price)
        note = ""
        if self.account_type == AccountType.CASH and o.quantity > 0 and o.quantity * price + fee > self.cash:
            # the open is above the close it was checked at (or a sale before it was cancelled): buy what the cash pays for
            wanted, q = o.quantity, math.floor(max(self.cash, 0.0) / price)
            while q > 0 and q * price + fee_model.get_order_fee(q, price) > self.cash:
                q -= 1
            if q <= 0:
                o.status = OrderStatus.CANCELED
                self._event(o, f"insufficient cash at the {day} open: {wanted:g} shares at {price:g} need "
                               f"${wanted * price + fee:,.2f} and the cash is ${self.cash:,.2f}; order canceled")
                return
            o.quantity, fee = float(q), fee_model.get_order_fee(q, price)
            note = (f"cut from {wanted:g} to {q:g} shares: at the {day} open ({price:g}) the cash (${self.cash:,.2f}) did not pay "
                    "for all of them")
            self.ctx.log("LOG", f"Order {o.id} ({o.symbol.value}): {note}")
        self.cash -= o.quantity * price + fee
        self._trade_flow(self.portfolio[o.symbol].quantity, o.quantity, price, fee)
        self._mark.setdefault(o.symbol.id.sid, open_price)    # a new holding's first reference: its open (already guarded)
        self.portfolio[o.symbol]._apply_fill(o.quantity, price, fee)
        self.traded += abs(o.quantity * price)
        o.status, o.price, o.fee, o.filled_on = OrderStatus.FILLED, price, fee, day
        self.fills.append(Fill(day, o.id, o.symbol.value, o.symbol.id.sid, o.quantity, price, fee, o.tag))
        self._event(o, note)

    def _corporate_actions(self, portal, day: date) -> None:
        held = {h.symbol.id.sid: h for h in self.portfolio.values() if h.invested and h.symbol.id.sid is not None}
        waiting = {o.symbol.id.sid for o in self.pending}
        sids = sorted(set(held) | waiting)
        if not sids:
            return
        splits = portal.rows_on("splits", day, sids, ["sid", "ratio"])     # from a year kept in memory: no query per day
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
                if abs(part) > 1e-9:                  # the fraction of a share is paid in cash (cash in lieu, as brokers do)
                    sid = int(r.sid)
                    price = self._mark.get(sid) or self._kept.get(sid) or h.average_price
                    self.cash += part * price
                    self._side_flow["long" if exact > 0 else "short"] += part * price
                    self.ctx.log("LOG", f"Split: {h.symbol.value} {part:+.4g} share paid in cash at {price:.4f}")
            for o in self.pending:                    # pending orders are also adjusted for the split
                if o.symbol.id.sid == int(r.sid):
                    q = math.trunc(o.quantity * ratio)
                    self._waiting[o.symbol] += q - o.quantity
                    o.quantity = q
        if not held:
            return
        divs = portal.rows_on("dividends", day, sorted(held), ["sid", "amount"])
        for r in divs.itertuples():
            h, last = held[int(r.sid)], self._mark.get(int(r.sid))
            if last and float(r.amount) >= last:
                self.ctx.log("LOG", f"Dividend: {h.symbol.value} {float(r.amount):g} a share on {day} is at or above its last close "
                                    f"{last:g}: the data must be wrong; not paid")
                continue
            got = h.quantity * float(r.amount)
            self.cash += got
            self.dividends += got
            self._side_flow["long" if h.quantity > 0 else "short"] += got

    # -- Close: mark to market, delistings --

    def market_close(self, day: date) -> None:
        held = [h for h in self.portfolio.values() if h.invested]
        if held:
            portal = self.ctx.market_portal(day)
            sids = [h.symbol.id.sid for h in held if h.symbol.id.sid is not None]
            px = portal.prices_on(sids, day, ("close",))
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
        if self._last_close is not None:
            # interest on the previous close's balance, at the rate known then, for each calendar day since (a weekend counts 3)
            prev_day, prev_cash, bm = self._last_close
            years = (day - prev_day).days / INTEREST_DAYS
            if prev_cash < 0 and self.account_type == AccountType.MARGIN:
                paid = -prev_cash * (MARGIN_INTEREST_RATE if bm is None else bm + DEBIT_SPREAD) * years
                self.cash -= paid
                self.interest += paid
            elif prev_cash > 0 and bm is not None:
                got = prev_cash * max(bm - CREDIT_SPREAD, 0.0) * years
                self.cash += got
                self.interest_earned += got
        if self._last_close is not None and self._borrow_per_year:
            # the shares borrowed overnight: the previous close's shorts, at that close's value and rate, for each calendar day since
            paid = self._borrow_per_year * (day - self._last_close[0]).days / INTEREST_DAYS
            self.cash -= paid
            self.borrow_fees += paid
            self._side_flow["short"] -= paid
        self._borrow_per_year = sum(-h.holdings_value * self.borrow_rate_of(h.symbol) for h in self.portfolio.values() if h.quantity < 0)
        if self._borrow_per_year and not self._said_borrow:
            self._said_borrow = True
            self.ctx.log("LOG", f"Shorts held at the close of {day} pay a borrow fee, ${self._borrow_per_year:,.2f} a year at today's value "
                                f"(default {SHORT_BORROW_RATE:.2%} a year; per stock: security.set_borrow_rate)")
        self._last_close = (day, self.cash, self.ctx.benchmark_rate(day) if self.cash else None)     # the rate for the night ahead
        if self.cash < 0 and not self._said_negative:
            self._said_negative = True
            self.ctx.log("LOG", f"Cash went below zero on {day} ({self.cash:,.2f}): "
                         + ("borrowed on margin at " + (f"{MARGIN_INTEREST_RATE:.2%} a year (no Treasury yield known)" if self._last_close[2] is None
                                                       else f"{self._last_close[2] + DEBIT_SPREAD:.2%} a year (1-month Treasury + {DEBIT_SPREAD:.1%})")
                            if self.account_type == AccountType.MARGIN
                            else "a cash account does not borrow, so buys are rejected until sales bring it back above zero"))
        values = [h.holdings_value for h in self.portfolio.values() if h.quantity]
        long, short = sum(v for v in values if v > 0), sum(v for v in values if v < 0)
        holdings = self.portfolio.total_holdings_value
        for side, now, before in (("long", long, self._side_value[0]), ("short", short, self._side_value[1])):
            self.side_pnl[side] += now - before + self._side_flow[side]
            self._side_flow[side] = 0.0
        self._side_value = (long, short)
        self.days.append(DayRecord(day, self.cash, holdings, self.cash + holdings, long, short,
                                   self.side_pnl["long"], self.side_pnl["short"], self.interest_earned - self.interest))
        if self.account_type == AccountType.MARGIN:
            self._check_margin(day, self.cash + holdings)

    def _check_margin(self, day: date, equity: float) -> None:
        """The close's margin check (module docstring): a warning, or a margin call whose orders fill at the next open."""
        held = [h for h in self.portfolio.values() if h.quantity]
        required = sum(abs(h.holdings_value) * self.maintenance_of(h) for h in held)
        if equity >= required:
            if held and equity - required < MARGIN_CALL_WARNING * equity:
                if not self._said_warning:
                    self._said_warning = True
                    self.ctx.log("LOG", f"Margin call warning on {day}: equity ${equity:,.2f}, maintenance margin ${required:,.2f} "
                                        f"(less than {MARGIN_CALL_WARNING:.0%} of equity left; said once)")
                self.ctx.margin_call_warning()
            return
        target, left = (1 - MARGIN_CALL_BUFFER) * equity, required
        requests = []
        for h in sorted(held, key=lambda h: (h.unrealized_profit, h.symbol.value)):     # the worst loser first
            if left <= target:
                break
            per_share = abs(h.holdings_value) / abs(h.quantity) * self.maintenance_of(h)
            if per_share <= 0:
                continue                              # no price: nothing to sell it at
            n = min(abs(h.quantity), math.ceil((left - target) / per_share - 1e-9))
            left -= n * per_share
            requests.append(SubmitOrderRequest(h.symbol, -math.copysign(n, h.quantity)))
        self.margin_calls += 1
        self.ctx.log("LOG", f"Margin call on {day}: equity ${equity:,.2f} is below the maintenance margin ${required:,.2f}; "
                            + ", ".join(f"{r.quantity:+g} {r.symbol.value}" for r in requests) + " at the next open")
        requests = self.ctx.margin_call(requests)
        for o in list(self.pending):
            now = self.portfolio[o.symbol].quantity
            if abs(now + o.quantity) > abs(now):
                self.cancel(o.id, "margin call: an order that adds to a position is canceled")
        for r in requests:
            self.submit(r.symbol, r.quantity, tag=r.tag)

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

    def _trade_flow(self, before: float, q: float, price: float, fee: float) -> None:
        """Book a fill of q shares (at price, with fee) of a holding of `before` shares to its side; across zero, the shares
        that close the old position to its side and the rest to the new one, the fee shared by shares."""
        after = before + q
        if before >= 0 and after >= 0:
            self._side_flow["long"] -= q * price + fee
        elif before <= 0 and after <= 0:
            self._side_flow["short"] -= q * price + fee
        else:
            closing = -before
            old, new = ("long", "short") if before > 0 else ("short", "long")
            share = closing / q
            self._side_flow[old] -= closing * price + fee * share
            self._side_flow[new] -= (q - closing) * price + fee * (1 - share)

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
        self._trade_flow(q, -q, price, fee)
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

    def _event(self, o: Order, message: str, quiet: bool = False) -> None:
        ev = OrderEvent(o.id, o.symbol, self.ctx.utc_time, o.status, o.direction,
                        o.price, o.quantity if o.status == OrderStatus.FILLED else 0.0, o.fee, message)
        if message and not quiet and o.status in (OrderStatus.CANCELED, OrderStatus.INVALID):
            self.ctx.log("LOG", f"Order {o.id} ({o.symbol.value} {o.quantity:+g}): {message}")
        self.ctx.order_event(ev)
