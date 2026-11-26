"""self.securities：SecurityManager 和 Security。

Security 的价格是当前时刻最后一根可见日线的原始价（日线引擎里，最后一根日线的复权价和原始价相同）。
取价格走引擎的 DataPortal，按"可见日"缓存，同一天里多次访问不重复读。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from quantlab.data import calendar as cal

from .symbol import Symbol

OPEN = time(9, 30)


class ExchangeHours:
    """security.exchange.hours：纽交所的交易时间。"""

    def is_date_open(self, d) -> bool:
        d = d.date() if isinstance(d, datetime) else d
        return cal.is_session(d)

    def is_open(self, at: datetime, extended_market_hours: bool = False) -> bool:
        d = at.date()
        return cal.is_session(d) and OPEN <= at.time() < cal.close_time(d)

    def get_next_market_open(self, at: datetime, extended_market_hours: bool = False) -> datetime:
        d = at.date()
        if cal.is_session(d) and at.time() < OPEN:
            return datetime.combine(d, OPEN)
        n = cal.next_session(d)
        return datetime.combine(n, OPEN)

    def get_next_market_close(self, at: datetime, extended_market_hours: bool = False) -> datetime:
        d = at.date()
        if cal.is_session(d) and at.time() < cal.close_time(d):
            return datetime.combine(d, cal.close_time(d))
        n = cal.next_session(d)
        return datetime.combine(n, cal.close_time(n))

    def get_previous_trading_day(self, d) -> date:
        d = d.date() if isinstance(d, datetime) else d
        return cal.prev_session(d)

    def get_next_trading_day(self, d) -> date:
        d = d.date() if isinstance(d, datetime) else d
        return cal.next_session(d)


class Exchange:
    def __init__(self):
        self.hours = ExchangeHours()
        self.time_zone = "America/New_York"

    @property
    def exchange_open(self) -> bool:
        return False                                      # 日线引擎里没有盘中


_HOURS = Exchange()


class Security:
    """一只订阅了的证券。price / open / high / low / close / volume 来自最后一根可见日线。"""

    def __init__(self, symbol: Symbol, ctx, resolution=None):
        from .brokerage import DEFAULT_SLIPPAGE, ConstantSlippageModel, InteractiveBrokersFeeModel
        self.symbol = symbol
        self._ctx = ctx
        self.resolution = resolution
        self.exchange = _HOURS
        self.type = symbol.security_type
        self.holdings = None                          # 回测里是 portfolio[symbol]（algorithm._add_security 挂上）
        self.fee_model = InteractiveBrokersFeeModel()
        self.slippage_model = ConstantSlippageModel(DEFAULT_SLIPPAGE)

    def set_fee_model(self, model) -> None:
        self.fee_model = model

    def set_slippage_model(self, model) -> None:
        self.slippage_model = model

    @property
    def invested(self) -> bool:
        return bool(self.holdings is not None and self.holdings.invested)

    def _bar(self) -> dict | None:
        return self._ctx.last_bar(self.symbol)

    def _field(self, name: str) -> float:
        b = self._bar()
        return float("nan") if b is None else b[name]

    @property
    def price(self) -> float:
        return self._field("close")

    close = price

    @property
    def open(self) -> float:
        return self._field("open")

    @property
    def high(self) -> float:
        return self._field("high")

    @property
    def low(self) -> float:
        return self._field("low")

    @property
    def volume(self) -> float:
        return self._field("volume")

    @property
    def has_data(self) -> bool:
        return self._bar() is not None

    @property
    def local_time(self) -> datetime:
        return self._ctx.algo_time

    @property
    def fundamentals(self):
        return self._ctx.fundamentals_of([self.symbol])[0]

    @property
    def is_tradable(self) -> bool:
        return self.has_data

    @property
    def is_delisted(self) -> bool:
        b = self._bar()
        return b is not None and (self._ctx.visible_through - b["date"]) > timedelta(days=10)

    def __repr__(self) -> str:
        return f"Security({self.symbol.value})"


class SecurityManager(dict):
    """self.securities：Symbol → Security。也可以用代码字符串当键（QC 允许 securities["SPY"]）。"""

    def _key(self, key):
        if isinstance(key, Symbol):
            return key
        if isinstance(key, str):
            for s in self:
                if s.value == key.upper():
                    return s
            raise KeyError(f"securities has no {key} (add_equity it first, or select it in the universe)")
        raise KeyError(key)

    def __getitem__(self, key) -> Security:
        k = self._key(key)
        try:
            return dict.__getitem__(self, k)
        except KeyError:
            raise KeyError(f"securities has no {k} (add_equity it first, or select it in the universe)") from None

    def __contains__(self, key) -> bool:
        try:
            return dict.__contains__(self, self._key(key))
        except KeyError:
            return False

    def contains_key(self, key) -> bool:
        return key in self

    @property
    def total(self) -> int:
        return len(self)
