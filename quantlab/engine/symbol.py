"""Identifiers and enums: Symbol, SecurityIdentifier, and Resolution, SecurityType, Market etc.

Same as QC: Symbol.value is the ticker "at the current time", Symbol.id is an identifier that does not change with the ticker (internally it is the sid).
Equality and hashing look only at sid, so a security whose ticker changed is the same Symbol before and after the backtest, and .value follows the algorithm's clock.

How .value follows the clock: while the engine runs it registers a "resolver" (_resolver) that turns the sid into the ticker at that time using the current DataPortal.
With no engine running (e.g. after the run ends), .value is the ticker recorded at creation.
"""
from __future__ import annotations

from enum import IntEnum

from quantlab.contracts.errors import NotSupported


class Resolution(IntEnum):
    TICK = 0
    SECOND = 1
    MINUTE = 2
    HOUR = 3
    DAILY = 4


class SecurityType(IntEnum):
    BASE = 0
    EQUITY = 1
    OPTION = 2
    COMMODITY = 3
    FOREX = 4
    FUTURE = 5
    CFD = 6
    CRYPTO = 7
    FUTURE_OPTION = 8
    INDEX = 9
    INDEX_OPTION = 10
    CRYPTO_FUTURE = 11


class Market:
    USA = "usa"


class DataNormalizationMode(IntEnum):
    RAW = 0
    ADJUSTED = 1
    SPLIT_ADJUSTED = 2
    TOTAL_RETURN = 3
    FORWARD_PANAMA_CANAL = 4
    BACKWARDS_PANAMA_CANAL = 5
    BACKWARDS_RATIO = 6
    SCALED_RAW = 7


class DayOfWeek(IntEnum):
    """Aligned with Python's date.weekday(): Monday is 0."""
    MONDAY = 0
    TUESDAY = 1
    WEDNESDAY = 2
    THURSDAY = 3
    FRIDAY = 4
    SATURDAY = 5
    SUNDAY = 6


class TimeZones:
    NEW_YORK = "America/New_York"
    UTC = "UTC"
    CHICAGO = "America/Chicago"
    LOS_ANGELES = "America/Los_Angeles"
    LONDON = "Europe/London"


# adjustment mode -> DataPortal.prices adjust
ADJUST = {None: "total", DataNormalizationMode.ADJUSTED: "total", DataNormalizationMode.TOTAL_RETURN: "total",
          DataNormalizationMode.RAW: "raw", DataNormalizationMode.SPLIT_ADJUSTED: "split"}


def adjust_of(mode) -> str:
    """DataNormalizationMode -> portal adjust. Unsupported modes raise NotSupported."""
    if mode in ADJUST:
        return ADJUST[mode]
    name = f"DataNormalizationMode.{DataNormalizationMode(mode).name}"
    raise NotSupported(name, 3 if mode != DataNormalizationMode.SCALED_RAW else 2)


def check_resolution(resolution, where: str) -> None:
    """Only daily bars are supported. Frequencies below daily raise NotSupported (layer 3)."""
    if resolution is None or resolution == Resolution.DAILY:
        return
    raise NotSupported(f"Resolution.{Resolution(resolution).name} in {where}", 3)


# -- Ticker resolver for the current time: registered while the engine runs --

_resolver: Resolver | None = None


class Resolver:
    """Converts between sid and ticker "at the current time". The engine and QuantBook each have an implementation, registered as _resolver while running."""

    def ticker(self, sid: int) -> str | None: ...
    def sid(self, ticker: str) -> int | None: ...


def set_resolver(resolver: Resolver | None) -> Resolver | None:
    """Register the current resolver and return the previous one (restore it when done)."""
    global _resolver
    old, _resolver = _resolver, resolver
    return old


class SecurityIdentifier:
    """An identifier that does not change with the ticker. Internally it is the sid; the string form is "QL<sid>" (e.g. QL1024)."""

    __slots__ = ("sid", "_value")

    def __init__(self, sid: int | None, value: str = ""):
        self.sid = None if sid is None else int(sid)
        self._value = value

    def __str__(self) -> str:
        return f"QL{self.sid}" if self.sid is not None else f"QL?{self._value}"

    __repr__ = __str__

    def __eq__(self, other) -> bool:
        if isinstance(other, SecurityIdentifier):
            return (self.sid, self.sid is None and self._value) == (other.sid, other.sid is None and other._value)
        return NotImplemented

    def __hash__(self) -> int:
        return hash(("sid", self.sid) if self.sid is not None else ("ticker", self._value))

    @property
    def symbol(self) -> str:
        return self._value


class Symbol:
    """One security. .value is the ticker at the current time (the external form, BRK.B), .id is the unchanging identifier. str() is the ticker."""

    __slots__ = ("id", "_value", "security_type")

    def __init__(self, sid: int | None, value: str, security_type: SecurityType = SecurityType.EQUITY):
        self.id = SecurityIdentifier(sid, value)
        self._value = value
        self.security_type = security_type

    @property
    def value(self) -> str:
        r = _resolver
        if r is not None and self.id.sid is not None:
            t = r.ticker(self.id.sid)
            if t:
                return t
        return self._value

    @property
    def sid(self) -> int | None:
        """Extension: the underlying sid (not in QC)."""
        return self.id.sid

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return self.value

    def __eq__(self, other) -> bool:
        if isinstance(other, Symbol):
            return self.id == other.id
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.id)

    def __lt__(self, other) -> bool:              # sorting: by sid (ones not found go last, then by ticker)
        if not isinstance(other, Symbol):
            return NotImplemented
        return _order(self) < _order(other)

    def __reduce__(self):
        return (Symbol, (self.id.sid, self._value, self.security_type))

    @staticmethod
    def create(ticker: str, security_type: SecurityType = SecurityType.EQUITY, market: str = Market.USA) -> Symbol:
        """Look up the sid in the ticker table at the current time. If not found (or no engine running), gives a Symbol with an empty sid."""
        if security_type != SecurityType.EQUITY:
            raise NotSupported(f"SecurityType.{SecurityType(security_type).name} in Symbol.create", 3)
        ticker = str(ticker).upper()
        sid = _resolver.sid(ticker) if _resolver is not None else None
        return Symbol(sid, ticker)


def _order(s: Symbol) -> tuple:
    return (s.id.sid is None, s.id.sid or 0, s._value)


