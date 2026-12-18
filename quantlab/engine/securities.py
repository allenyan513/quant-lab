"""self.securities: SecurityManager and Security.

A Security's price is the raw price of the last visible daily bar at the current time (in the daily engine, the last bar's adjusted and raw prices are the same).
Prices are fetched through the engine's DataPortal and cached by "visible day", so repeated access within one day does not re-read.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from quantlab.data import calendar as cal

from .brokerage import DEFAULT_SLIPPAGE, ConstantSlippageModel, InteractiveBrokersFeeModel
from .symbol import Symbol

OPEN = time(9, 30)


class ExchangeHours:
    """security.exchange.hours: NYSE trading hours."""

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
        return False                                      # no intraday in the daily engine


_HOURS = Exchange()


class Security:
    """A subscribed security. price / open / high / low / close / volume come from the last visible daily bar."""

    def __init__(self, symbol: Symbol, ctx, resolution=None):
        self.symbol = symbol
        self._ctx = ctx
        self.resolution = resolution
        self.exchange = _HOURS
        self.type = symbol.security_type
        self.holdings = None                          # in a backtest it is portfolio[symbol] (attached by algorithm._add_security)
        self.fee_model = InteractiveBrokersFeeModel()
        self.slippage_model = ConstantSlippageModel(DEFAULT_SLIPPAGE)
        self.leverage: float | None = None            # None: the account's (1 in a cash account, MARGIN_LEVERAGE in a margin one)
        self.borrow_rate: float | None = None         # None: SHORT_BORROW_RATE (brokerage.py)
        self.maintenance_margin: float | None = None  # None: MAINTENANCE_MARGIN_LONG / _SHORT by direction (brokerage.py)

    def set_leverage(self, leverage: float) -> None:
        """Leverage for this security; counts only in a margin account (brokerage.py)."""
        if not leverage or leverage < 1:
            raise ValueError(f"leverage must be at least 1, got {leverage}")
        self.leverage = float(leverage)

    def set_maintenance_margin(self, rate: float) -> None:
        """Maintenance margin of this security, long or short, as a share of |value|, e.g. 0.5 for a volatile stock (a margin account only)."""
        if rate is None or not 0 < rate <= 1:
            raise ValueError(f"maintenance margin must be above 0 and at most 1, got {rate}")
        self.maintenance_margin = float(rate)

    def set_borrow_rate(self, rate: float) -> None:
        """Yearly borrow fee of shorting this security, e.g. 0.30 for a hard-to-borrow stock (default SHORT_BORROW_RATE, brokerage.py)."""
        if rate is None or not rate >= 0:
            raise ValueError(f"borrow rate must be 0 or more a year, got {rate}")
        self.borrow_rate = float(rate)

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
    """self.securities: Symbol -> Security. A ticker string also works as the key (securities["SPY"])."""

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
