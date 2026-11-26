"""Universe: add_universe, UniverseSettings, SecurityChanges.

The selection function receives the fundamental objects of all securities that have a price at that time (list[Fundamental]) and returns the list of selected Symbols.
Returning Universe.UNCHANGED means no change; returning an empty list means subscribing to none (old algorithms keep the Symbols themselves, not subscribed).
By default selection runs once at 00:00 on each trading day; universe_settings.schedule.on(date_rule) changes the frequency.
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
    """The return value of add_universe. selector(list[Fundamental]) -> list[Symbol] | Universe.UNCHANGED."""
    selector: Callable
    settings: UniverseSettings
    members: set = field(default_factory=set)          # the currently selected Symbols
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
