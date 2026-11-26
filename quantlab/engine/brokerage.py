"""交易：账户、下单、成交、公司行为（2026-11-26，QC 的第二层里最常用的一块）。名字和用法照 QC 的 Python 接口：

    self.portfolio                     账户：cash、total_portfolio_value、invested，portfolio[symbol] 是一只的持仓
    self.market_order(symbol, 股数)     市价单；market_on_open_order 一样（日线引擎里市价单本来就在开盘成交）
    self.set_holdings(symbol, 比例)     调到占总资产的这个比例；也收 [PortfolioTarget(symbol, 比例), …]
    self.liquidate(symbol=None)         清仓（不给 symbol：全部）
    self.transactions                   get_open_orders、cancel_open_orders、get_orders
    on_order_event(order_event)         每笔成交、取消回调一次
    security.set_fee_model / set_slippage_model，self.set_security_initializer(函数)

**成交规则**（回测和以后的纸面交易用同一套）：

- 在时刻 t 下的单，在 t 之后的第一个开盘（09:30）按开盘价成交。开盘前下的（选股 00:00、09:00 的定时事件）当天开盘成交；
  开盘以后下的（盘中的定时事件、收盘的 on_data、收盘后）下一个交易日开盘成交。
- 价格是不复权的原始开盘价，再加滑点（默认 5 个基点：买贵、卖便宜）。手续费默认照 IB：每股 0.005 美元，最低 1 美元，
  最多成交额的 1%。那天没有开盘价（停牌、退市）的单取消，回调里说明原因。
- 开盘那一刻先处理公司行为：拆股（股数 × 比例，成本 ÷ 比例），分红（除息日按持股数把现金打进账户；空头要付）。
- 收盘按收盘价记净值。持有的证券连续 5 个交易日没有价格：当作退市，按最后一个收盘价清掉。
- 价格保护：开盘价和前一天收盘价差了 5 倍以上、当天又没有拆股记录，订单取消（日志里说明）。真实数据里有这种坏价格
  （2025 年的 USDE 在 13 美元和 1 美元之间来回跳，像是混进了同名稳定币的价格），不拦的话会按错的价格买成几十倍的仓位。
- 现金可以是负的（相当于借钱，不算利息）。set_holdings 按总资产的 99.75% 算（QC 的 free_portfolio_value_percentage），
  留一点余量给开盘价和收盘价的差。

**时点**：成交和公司行为用的是"当天收盘"时刻的 DataPortal（开盘价、拆股、分红的 known_date 都是当天），
算法在开盘之后的事件里看得到成交价——现实里开盘以后也知道开盘价。算法自己的数据仍然只到前一天收盘。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import IntEnum

from .symbol import Symbol

OPEN_TIME = time(9, 30)
FREE_PORTFOLIO_VALUE_PERCENTAGE = 0.0025
DELIST_AFTER = 5                      # 持有的证券连续这么多个交易日没有价格：当作退市
PRICE_BAND = 5.0                      # 开盘价和前一天收盘价差了这么多倍、当天又没有拆股：当作数据有问题，订单取消


# —— 枚举（数值和 QC 一样）——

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


# —— 手续费和滑点 ——

class InteractiveBrokersFeeModel:
    """IB 的固定费率：每股 0.005 美元，最低 1 美元，最多成交额的 1%。"""

    def get_order_fee(self, quantity: float, price: float) -> float:
        value = abs(quantity) * price
        return min(max(abs(quantity) * 0.005, 1.0), value * 0.01)


class ConstantFeeModel:
    """每笔固定金额（QC：ConstantFeeModel(fee)）。ConstantFeeModel(0) 就是不收手续费。"""

    def __init__(self, fee: float, currency: str = "USD"):
        self.fee = float(fee)

    def get_order_fee(self, quantity: float, price: float) -> float:
        return self.fee


class ConstantSlippageModel:
    """按比例的滑点（QC：ConstantSlippageModel(0.0005) = 5 个基点）。买的成交价高一点，卖的低一点。"""

    def __init__(self, slippage_percent: float):
        self.slippage_percent = float(slippage_percent)

    def get_slippage_approximation(self, price: float) -> float:
        return price * self.slippage_percent


class NullSlippageModel(ConstantSlippageModel):
    def __init__(self):
        super().__init__(0.0)


DEFAULT_SLIPPAGE = 0.0005


# —— 订单 ——

@dataclass
class Order:
    id: int
    symbol: Symbol
    quantity: float
    type: OrderType
    time: datetime                     # 提交的时刻（算法的时钟）
    tag: str = ""
    status: OrderStatus = OrderStatus.SUBMITTED
    price: float = 0.0                 # 成交价（含滑点）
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
    """on_order_event 收到的东西。"""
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
    """market_order 等返回的东西：拿它看订单的状态、取消。"""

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
    """一只的目标仓位。quantity：在框架里（framework.py）是**股数**；传给 set_holdings([…]) 时是**占总资产的比例**。
    两种用法都和 QC 一样。"""
    symbol: Symbol | str
    quantity: float
    tag: str = ""

    @staticmethod
    def percent(algorithm, symbol, percent: float, tag: str = "") -> PortfolioTarget | None:
        """占总资产 percent 的目标，换算成股数（按能看到的最新收盘价，留 0.25% 余量，往 0 取整）。
        没有价格时返回 None（QC 也是）。"""
        sym = algorithm.symbol(symbol) if isinstance(symbol, str) else symbol
        price = algorithm.portfolio[sym].price
        if not math.isfinite(price) or price <= 0:
            return None
        value = algorithm.portfolio.total_portfolio_value * (1 - FREE_PORTFOLIO_VALUE_PERCENTAGE) * float(percent)
        return PortfolioTarget(sym, math.trunc(value / price), tag)


# —— 持仓和账户 ——

class SecurityHolding:
    """一只证券的持仓：self.portfolio[symbol]。"""

    def __init__(self, symbol: Symbol, broker: Broker):
        self.symbol = symbol
        self._broker = broker
        self.quantity = 0.0
        self.average_price = 0.0
        self.total_fees = 0.0
        self.realized_profit = 0.0     # 平仓赚的（不含手续费）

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
        if not self.quantity:                     # 先看股数：清过仓的不去查价格（账户里留着所有碰过的证券）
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
        """一笔成交改持仓：加仓更新平均成本，减仓记已实现盈亏，穿过 0 的从新的价格重新算。"""
        q0, q = self.quantity, quantity
        self.total_fees += fee
        if q0 == 0 or (q0 > 0) == (q > 0):                          # 开仓、加仓
            self.average_price = (q0 * self.average_price + q * price) / (q0 + q)
            self.quantity = q0 + q
            return
        closing = min(abs(q), abs(q0)) * (1 if q0 > 0 else -1)      # 平掉的那部分（带原来的方向）
        self.realized_profit += closing * (price - self.average_price)
        self.quantity = q0 + q
        if self.quantity == 0:
            self.average_price = 0.0
        elif (self.quantity > 0) != (q0 > 0):                        # 反手：剩下的按这次的价格算
            self.average_price = price

    def __repr__(self) -> str:
        return f"SecurityHolding({self.symbol.value} {self.quantity:+g} @ {self.average_price:.4g})"


class SecurityPortfolioManager(dict):
    """self.portfolio：Symbol → SecurityHolding。没有持仓的证券也能取（数量 0）。也可以用代码字符串当键。"""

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
        """扩展：有持仓的那些。"""
        return {s: h for s, h in self.items() if h.invested}


class SecurityTransactionManager:
    """self.transactions。"""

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


# —— 模拟的券商 ——

@dataclass
class DayRecord:
    """每个交易日收盘后的账户。"""
    day: date
    cash: float
    holdings: float
    equity: float


@dataclass
class Fill:
    """成交记录（写进运行目录的 trades.csv）。"""
    day: date
    order_id: int
    symbol: str
    sid: int | None
    quantity: float
    price: float
    fee: float
    tag: str


class Broker:
    """算法和"市场"之间的那一层。ctx 是引擎（loop.Engine）：拿时钟、DataPortal、代码、回调、日志。"""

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
        self.traded = 0.0                         # 成交额合计（换手率用）
        self._next_id = 1
        self._missing: dict[Symbol, int] = {}     # 持仓连续几天没有价格
        self._close: dict[int, float] = {}        # 今天收盘价（sid → 价格），收盘以后才有

    # —— 给持仓、账户用 ——

    def symbol(self, ticker) -> Symbol:
        return self.ctx.symbol(ticker)

    def price_of(self, symbol: Symbol) -> float:
        sid = symbol.id.sid
        if sid is not None and sid in self._close:
            return self._close[sid]
        if sid is not None and hasattr(self.ctx, "prefetch_bars"):
            held = [h.symbol.id.sid for h in self.portfolio.values() if h.quantity]
            self.ctx.prefetch_bars([sid, *held])     # 一次查完全部持仓，后面的直接用缓存
        bar = self.ctx.last_bar(symbol)
        return float("nan") if bar is None else bar["close"]

    def set_cash(self, cash: float) -> None:
        """initialize 里的 set_cash：还没成交过才能改。"""
        if self.fills:
            raise RuntimeError("there are fills already; set_cash is no longer allowed")
        self.cash = self.start_cash = float(cash)

    # —— 下单 ——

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
        """调到占总资产 target 的比例要买卖多少股（整股，往 0 的方向取整）。按现在能看到的最新价格算。"""
        price = self.price_of(symbol)
        if not math.isfinite(price) or price <= 0:
            return 0.0
        value = self.portfolio.total_portfolio_value * (1 - FREE_PORTFOLIO_VALUE_PERCENTAGE) * float(target)
        want = math.trunc(value / price)
        pending = sum(o.quantity for o in self.pending if o.symbol == symbol)
        return want - self.portfolio[symbol].quantity - pending

    # —— 开盘：公司行为、成交 ——

    def market_open(self, day: date) -> None:
        """day 这天开盘。portal 是"day 收盘"时刻的（看得到 day 的开盘价、拆股、分红）。"""
        self._close = {}
        if not self.pending and not any(h.invested for h in self.portfolio.values()):
            return                                    # 空仓、没有挂单：不碰数据（不下单的算法照旧快）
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
        # 先卖后买：卖出的钱先到账（现金可以是负的，所以顺序只影响中间过程，不影响结果）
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
            for o in self.pending:                    # 挂着的单也跟着拆股调整股数（QC 也这样）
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

    # —— 收盘：记净值、退市 ——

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

    # —— 回调 ——

    def _event(self, o: Order, message: str) -> None:
        ev = OrderEvent(o.id, o.symbol, self.ctx.utc_time, o.status, o.direction,
                        o.price, o.quantity if o.status == OrderStatus.FILLED else 0.0, o.fee, message)
        if message and o.status in (OrderStatus.CANCELED, OrderStatus.INVALID):
            self.ctx.log("LOG", f"Order {o.id} ({o.symbol.value} {o.quantity:+g}): {message}")
        self.ctx.order_event(ev)
