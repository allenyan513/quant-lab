"""The timetable within a day. For each trading day D, in US Eastern time, in order:

| # | Time | Event | Data visible through |
|---|---|---|---|
| 1 | 00:00 | Universe selection (when it is due today) | D-1 close |
| 2 | 00:00 | on_securities_changed (when there are changes, right after selection) | D-1 close |
| 3 | before the open: scheduled events, by time | registered functions | D-1 close |
| 4 | scheduled events between 09:30 and 16:00 | registered functions | D-1 close |
| 5 | close (16:00; half-day 13:00) | on_data(slice), with D's daily bar | D close |
| 6 | scheduled events after the close (including ones exactly at the close) | registered functions | D close |
| 7 | 23:59 | on_end_of_day | D close |

Order at the same time: selection < on_data < scheduled events (in registration order) < on_end_of_day.
Which day the data is visible through does not depend on this table itself but on the DataPortal: before each event the clock is set to its time, and the portal decides by time on its own.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time

from quantlab.data import calendar as cal

END_OF_DAY = time(23, 59)
SELECT, ON_DATA, SCHEDULED, END = 0, 1, 2, 3


@dataclass(frozen=True)
class Event:
    at: datetime                 # no timezone, US Eastern
    order: int                   # order at the same time
    seq: int
    kind: str                    # name used in logs and errors
    call: Callable[[], None]

    def key(self) -> tuple:
        return (self.at, self.order, self.seq)


def timeline(day: date, *, select: Callable | None, scheduled: list, on_data: Callable | None,
             end_of_day: Callable | None) -> list[Event]:
    """One day's events, sorted. scheduled is a list of ScheduledEvent; if select / on_data / end_of_day is None it is not queued."""
    out: list[Event] = []
    if select is not None:
        out.append(Event(datetime.combine(day, time(0, 0)), SELECT, 0, "universe selection", select))
    for ev in scheduled:
        for t in ev.times_on(day):
            out.append(Event(datetime.combine(day, t), SCHEDULED, ev.seq, f"scheduled event {ev.name}", ev.callback))
    if on_data is not None:
        out.append(Event(datetime.combine(day, cal.close_time(day)), ON_DATA, 0, "on_data", on_data))
    if end_of_day is not None:
        out.append(Event(datetime.combine(day, END_OF_DAY), END, 0, "on_end_of_day", end_of_day))
    return sorted(out, key=Event.key)
