"""股票池：add_universe、UniverseSettings、SecurityChanges。

选择函数收到当时全部有价格的证券的基本面对象（list[Fundamental]），返回选中的 Symbol 列表。
返回 Universe.UNCHANGED 表示不变；返回空列表就是一个都不订阅（旧算法自己存下 Symbol，不订阅）。
默认每个交易日的 00:00 选一次；universe_settings.schedule.on(date_rule) 改频率。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from .schedule import DateRule, DateRules
from .symbol import DataNormalizationMode, Resolution


class _Unchanged:
    def __repr__(self) -> str:
        return "Universe.UNCHANGED"


UNCHANGED = _Unchanged()


class UniverseSchedule:
    def __init__(self):
        self.rule: DateRule | None = None

    def on(self, date_rule: DateRule) -> None:
        if not isinstance(date_rule, DateRule):
            raise TypeError("universe_settings.schedule.on needs a date rule made by self.date_rules")
        self.rule = date_rule

    def fires_on(self, d) -> bool:
        return (self.rule or DateRules().every_day()).fires_on(d)


class UniverseSettings:
    def __init__(self):
        self.resolution = Resolution.DAILY
        self.schedule = UniverseSchedule()
        self.data_normalization_mode = DataNormalizationMode.ADJUSTED
        self.fill_forward = True
        self.extended_market_hours = False
        self.minimum_time_in_universe = None
        self.leverage = 1.0
        self.asynchronous = False


@dataclass
class Universe:
    """add_universe 的返回值。selector(list[Fundamental]) -> list[Symbol] | Universe.UNCHANGED。"""
    selector: Callable
    settings: UniverseSettings
    members: set = field(default_factory=set)          # 当前选中的 Symbol
    UNCHANGED = UNCHANGED

    @property
    def selected(self) -> set:
        return set(self.members)


@dataclass
class SecurityChanges:
    added_securities: list = field(default_factory=list)
    removed_securities: list = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.added_securities) + len(self.removed_securities)

    def __bool__(self) -> bool:
        return self.count > 0

    def __repr__(self) -> str:
        return (f"SecurityChanges(added {len(self.added_securities)}, removed {len(self.removed_securities)})")
