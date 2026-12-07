"""Scheduling: ScheduleManager, DateRules, TimeRules.

A date rule answers "should it fire on this day", a time rule answers "at which times of this day does it fire". Trading days come from the NYSE calendar,
so future dates (the daily production D) can be computed too. The symbol parameter in rules only determines "which market"; we only have US stocks, so it is accepted and ignored.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import lru_cache

from quantlab.core.errors import NotSupported
from quantlab.data import calendar as cal

from .symbol import DayOfWeek

OPEN = time(9, 30)
MIN_EVERY = timedelta(minutes=30)          # minimum interval of every() in a backtest


@lru_cache(maxsize=512)
def _month_sessions(y: int, m: int) -> tuple[date, ...]:
    first = date(y, m, 1)
    last = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
    return tuple(cal.sessions_between(first, last))


@lru_cache(maxsize=4096)
def _week_sessions(monday: date) -> tuple[date, ...]:
    return tuple(cal.sessions_between(monday, monday + timedelta(days=6)))


@lru_cache(maxsize=64)
def _year_sessions(y: int) -> tuple[date, ...]:
    return tuple(cal.sessions_between(date(y, 1, 1), date(y, 12, 31)))


def close_of(d: date) -> time:
    return cal.close_time(d)


# -- Date rules --


@dataclass(frozen=True)
class DateRule:
    name: str
    test: Callable[[date], bool]

    def fires_on(self, d: date) -> bool:
        return cal.is_session(d) and self.test(d)


def _nth(days: tuple[date, ...], k: int) -> date | None:
    if not days or k >= len(days) or -k > len(days):
        return None
    return days[k]


class DateRules:
    """self.date_rules."""

    def every_day(self, symbol=None) -> DateRule:
        return DateRule("every_day", lambda d: True)

    def every(self, *days) -> DateRule:
        if len(days) == 1 and isinstance(days[0], list | tuple | set):
            days = tuple(days[0])
        wanted = {int(DayOfWeek(d)) for d in days}
        names = ",".join(DayOfWeek(d).name for d in sorted(wanted))
        return DateRule(f"every({names})", lambda d: d.weekday() in wanted)

    def on(self, *args) -> DateRule:
        """on(year, month, day), or on(date / datetime, ...): the given days."""
        if len(args) == 3 and all(isinstance(a, int) for a in args):
            wanted = {date(*args)}
        else:
            wanted = {a.date() if isinstance(a, datetime) else a for a in args}
        return DateRule(f"on({','.join(str(d) for d in sorted(wanted))})", lambda d: d in wanted)

    def today(self) -> DateRule:
        raise NotImplementedError("date_rules.today only makes sense in live trading and is not implemented yet")

    def week_start(self, symbol=None, days_offset: int = 0) -> DateRule:
        return DateRule(f"week_start({days_offset})",
                        lambda d: _nth(_week_sessions(d - timedelta(days=d.weekday())), days_offset) == d)

    def week_end(self, symbol=None, days_offset: int = 0) -> DateRule:
        return DateRule(f"week_end({days_offset})",
                        lambda d: _nth(_week_sessions(d - timedelta(days=d.weekday())), -1 - days_offset) == d)

    def month_start(self, symbol=None, days_offset: int = 0) -> DateRule:
        return DateRule(f"month_start({days_offset})",
                        lambda d: _nth(_month_sessions(d.year, d.month), days_offset) == d)

    def month_end(self, symbol=None, days_offset: int = 0) -> DateRule:
        return DateRule(f"month_end({days_offset})",
                        lambda d: _nth(_month_sessions(d.year, d.month), -1 - days_offset) == d)

    def year_start(self, symbol=None, days_offset: int = 0) -> DateRule:
        return DateRule(f"year_start({days_offset})", lambda d: _nth(_year_sessions(d.year), days_offset) == d)

    def year_end(self, symbol=None, days_offset: int = 0) -> DateRule:
        return DateRule(f"year_end({days_offset})", lambda d: _nth(_year_sessions(d.year), -1 - days_offset) == d)


# -- Time rules --


@dataclass(frozen=True)
class TimeRule:
    name: str
    times: Callable[[date], list[time]]       # which times of this day (sorted)
    every: timedelta | None = None            # interval of every() (the engine uses it to write the "interval was enlarged" log)


def _shift(d: date, t: time, minutes: float) -> time:
    out = datetime.combine(d, t) + timedelta(minutes=minutes)
    if out.date() != d:
        raise ValueError(f"time falls outside the day: {t} offset by {minutes} minutes")
    return out.time()


class TimeRules:
    """self.time_rules."""

    def at(self, hour: int, minute: int = 0, second: int = 0, time_zone=None) -> TimeRule:
        if time_zone not in (None, "America/New_York"):
            raise NotSupported(f"time zone {time_zone} in time_rules.at", 3)
        t = time(hour, minute, second)
        return TimeRule(f"at({t:%H:%M:%S})", lambda d: [t])

    @property
    def midnight(self) -> TimeRule:
        return TimeRule("midnight", lambda d: [time(0, 0)])

    @property
    def noon(self) -> TimeRule:
        return TimeRule("noon", lambda d: [time(12, 0)])

    @property
    def now(self) -> TimeRule:
        raise NotImplementedError("time_rules.now only makes sense in live trading and is not implemented yet")

    def before_market_open(self, symbol=None, minutes_before_open: float = 0, extended_market_open: bool = False) -> TimeRule:
        return TimeRule(f"before_market_open({minutes_before_open})", lambda d: [_shift(d, OPEN, -minutes_before_open)])

    def after_market_open(self, symbol=None, minutes_after_open: float = 0, extended_market_open: bool = False) -> TimeRule:
        return TimeRule(f"after_market_open({minutes_after_open})", lambda d: [_shift(d, OPEN, minutes_after_open)])

    def before_market_close(self, symbol=None, minutes_before_close: float = 0, extended_market_close: bool = False) -> TimeRule:
        return TimeRule(f"before_market_close({minutes_before_close})",
                        lambda d: [_shift(d, close_of(d), -minutes_before_close)])

    def after_market_close(self, symbol=None, minutes_after_close: float = 0, extended_market_close: bool = False) -> TimeRule:
        return TimeRule(f"after_market_close({minutes_after_close})",
                        lambda d: [_shift(d, close_of(d), minutes_after_close)])

    def every(self, interval: timedelta) -> TimeRule:
        """Once every `interval` within a day (from 00:00). An interval below 30 minutes counts as 30 minutes (daily engine)."""
        if not isinstance(interval, timedelta) or interval <= timedelta(0):
            raise ValueError("time_rules.every needs a positive timedelta")
        step = max(interval, MIN_EVERY)

        def times(d: date) -> list[time]:
            out, t = [], datetime.combine(d, time(0, 0))
            while t.date() == d:
                out.append(t.time())
                t += step
            return out
        return TimeRule(f"every({interval})", times, every=interval)


# -- Registered events --


@dataclass
class ScheduledEvent:
    name: str
    date_rule: DateRule
    time_rule: TimeRule
    callback: Callable
    seq: int
    enabled: bool = True
    fired: int = field(default=0)

    def times_on(self, d: date) -> list[time]:
        if not self.enabled or not self.date_rule.fires_on(d):
            return []
        return self.time_rule.times(d)


TRAIN_FIRST = 1_000_000


class ScheduleManager:
    """self.schedule. on(date_rule, time_rule, function) registers an event; the engine puts it into each day's order by time."""

    def __init__(self, live_mode: bool = False):
        self.events: list[ScheduledEvent] = []
        self._live = live_mode

    def on(self, *args) -> ScheduledEvent:
        """on(date_rule, time_rule, callback) or on(name, date_rule, time_rule, callback)."""
        if len(args) == 4:
            name, date_rule, time_rule, callback = args
        elif len(args) == 3:
            date_rule, time_rule, callback = args
            name = getattr(callback, "__name__", "event")
        else:
            raise TypeError("schedule.on takes (date_rule, time_rule, callback), optionally preceded by a name")
        if not isinstance(date_rule, DateRule) or not isinstance(time_rule, TimeRule):
            raise TypeError("schedule.on: the first two arguments must come from self.date_rules and self.time_rules")
        if not callable(callback):
            raise TypeError("schedule.on: the third argument must be callable")
        ev = ScheduledEvent(str(name), date_rule, time_rule, callback, len(self.events))
        self.events.append(ev)
        return ev

    def remove(self, event: ScheduledEvent) -> None:
        event.enabled = False

    def check_training(self) -> None:
        if self._live:
            from .training import TrainingError  # lazy: loads pandas
            raise TrainingError("training inside a strategy runs only in backtests; daily production scores with a "
                                "frozen model (strategies/<name>/model_<version>.py, one per version)")

    def training(self, *args) -> ScheduledEvent:
        """schedule.training(date_rule, time_rule, callback): QC's name for a scheduled event that trains a model
        (quantlab/engine/training.py). Same timing rules as on(); it runs before the other scheduled events at the
        same time, so a model trained at 09:00 already scores at 09:00. Backtests only: in live mode (daily production) it raises."""
        self.check_training()
        if len(args) != 3:
            raise TypeError("schedule.training takes (date_rule, time_rule, callback)")
        date_rule, time_rule, callback = args
        ev = self.on(f"train: {getattr(callback, '__name__', 'model')}", date_rule, time_rule, callback)
        ev.seq -= TRAIN_FIRST                          # before the other events at the same time, whatever the order of registration
        return ev
