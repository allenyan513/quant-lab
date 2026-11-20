"""标识和枚举：Symbol、SecurityIdentifier，以及 Resolution、SecurityType、Market 等（M3 文档第 5 节）。

和 QC 一样：Symbol.value 是"当前时刻"的代码，Symbol.id 是不随代码变的标识（内部就是 sid）。
相等和哈希只看 sid，所以改过代码的证券在回测前后是同一个 Symbol，.value 随算法的时钟变。

.value 怎么随时钟变：引擎运行时登记一个"解析器"（_resolver），它按当前的 DataPortal 把 sid 换成当时的代码。
没有引擎在跑时（比如运行结束以后），.value 是创建时记下的代码。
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
    """和 Python 的 date.weekday() 对齐：星期一是 0。"""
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


# 调整方式 → DataPortal.prices 的 adjust
ADJUST = {None: "total", DataNormalizationMode.ADJUSTED: "total", DataNormalizationMode.TOTAL_RETURN: "total",
          DataNormalizationMode.RAW: "raw", DataNormalizationMode.SPLIT_ADJUSTED: "split"}


def adjust_of(mode) -> str:
    """DataNormalizationMode → portal 的 adjust。不支持的方式抛 NotSupported。"""
    if mode in ADJUST:
        return ADJUST[mode]
    name = f"DataNormalizationMode.{DataNormalizationMode(mode).name}"
    raise NotSupported(name, 3 if mode != DataNormalizationMode.SCALED_RAW else 2)


def check_resolution(resolution, where: str) -> None:
    """只支持日线。日线以下的频率抛 NotSupported（第三层）。"""
    if resolution is None or resolution == Resolution.DAILY:
        return
    raise NotSupported(f"{where} 的 Resolution.{Resolution(resolution).name}", 3)


# —— 当前时刻的代码解析器：引擎运行时登记 ——

_resolver: Resolver | None = None


class Resolver:
    """把 sid 和代码按"当前时刻"互相换算。引擎和 QuantBook 各有一个实现，运行时登记成 _resolver。"""

    def ticker(self, sid: int) -> str | None: ...
    def sid(self, ticker: str) -> int | None: ...


def set_resolver(resolver: Resolver | None) -> Resolver | None:
    """登记当前的解析器，返回原来的（用完了还原）。"""
    global _resolver
    old, _resolver = _resolver, resolver
    return old


class SecurityIdentifier:
    """不随代码变的标识。内部是 sid；字符串写法 "QL<sid>"（例如 QL1024）。"""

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
    """一只证券。.value 是当前时刻的代码（对外的写法，BRK.B），.id 是不变的标识。str() 是代码。"""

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
        """扩展：底下的 sid（QC 没有）。"""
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

    def __lt__(self, other) -> bool:              # 排序：按 sid（找不到的排最后，再按代码）
        if not isinstance(other, Symbol):
            return NotImplemented
        return _order(self) < _order(other)

    def __reduce__(self):
        return (Symbol, (self.id.sid, self._value, self.security_type))

    @staticmethod
    def create(ticker: str, security_type: SecurityType = SecurityType.EQUITY, market: str = Market.USA) -> Symbol:
        """按当前时刻的代码表找 sid。找不到（或没有引擎在跑）给一个 sid 为空的 Symbol。"""
        if security_type != SecurityType.EQUITY:
            raise NotSupported(f"Symbol.create 的 SecurityType.{SecurityType(security_type).name}", 3)
        ticker = str(ticker).upper()
        sid = _resolver.sid(ticker) if _resolver is not None else None
        return Symbol(sid, ticker)


def _order(s: Symbol) -> tuple:
    return (s.id.sid is None, s.id.sid or 0, s._value)


