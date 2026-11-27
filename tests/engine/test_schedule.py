"""Scheduling: one test for each date rule and time rule; a holiday at the start of the month; before_market_close on a half-day."""
from datetime import date, time, timedelta

import pytest

from quantlab.data import calendar as cal
from quantlab.engine.schedule import DateRules, ScheduleManager, TimeRules
from quantlab.engine.symbol import DayOfWeek

R, T = DateRules(), TimeRules()


def fired(rule, first, last):
    return [d for d in cal.sessions_between(first, last) if rule.fires_on(d)]


def test_every_day():
    assert fired(R.every_day(), date(2024, 7, 1), date(2024, 7, 8)) == cal.sessions_between(date(2024, 7, 1),
                                                                                               date(2024, 7, 8))


def test_every_weekdays():
    got = fired(R.every(DayOfWeek.MONDAY, DayOfWeek.FRIDAY), date(2024, 1, 8), date(2024, 1, 21))
    assert got == [date(2024, 1, 8), date(2024, 1, 12), date(2024, 1, 19)]   # January 15 (Monday) is Martin Luther King Jr. Day


def test_month_start_skips_holiday():
    got = fired(R.month_start(), date(2023, 12, 1), date(2024, 3, 31))
    assert got == [date(2023, 12, 1), date(2024, 1, 2), date(2024, 2, 1), date(2024, 3, 1)]   # New Year's Day, market closed
    assert fired(R.month_start(days_offset=1), date(2024, 1, 1), date(2024, 1, 31)) == [date(2024, 1, 3)]


def test_month_end_skips_holiday():
    assert fired(R.month_end(), date(2024, 3, 1), date(2024, 3, 31)) == [date(2024, 3, 28)]   # March 29 is Good Friday
    assert fired(R.month_end(days_offset=1), date(2024, 3, 1), date(2024, 3, 31)) == [date(2024, 3, 27)]


def test_week_start_and_end():
    assert fired(R.week_start(), date(2024, 1, 15), date(2024, 1, 21)) == [date(2024, 1, 16)]
    assert fired(R.week_end(), date(2024, 3, 25), date(2024, 3, 31)) == [date(2024, 3, 28)]
    assert fired(R.week_start(days_offset=2), date(2024, 1, 15), date(2024, 1, 21)) == [date(2024, 1, 18)]


def test_on_specific_day():
    assert fired(R.on(2024, 7, 3), date(2024, 7, 1), date(2024, 7, 31)) == [date(2024, 7, 3)]
    assert fired(R.on(date(2024, 7, 4)), date(2024, 7, 1), date(2024, 7, 31)) == []      # Independence Day, market closed


def test_year_start_and_end():
    assert fired(R.year_start(), date(2023, 12, 1), date(2024, 1, 31)) == [date(2024, 1, 2)]
    assert fired(R.year_end(), date(2023, 12, 1), date(2024, 1, 31)) == [date(2023, 12, 29)]


def test_time_rules():
    d = date(2024, 7, 2)
    assert T.at(9, 0).times(d) == [time(9, 0)]
    assert T.midnight.times(d) == [time(0, 0)]
    assert T.before_market_open(None, 30).times(d) == [time(9, 0)]
    assert T.after_market_open(None, 30).times(d) == [time(10, 0)]
    assert T.before_market_close(None, 10).times(d) == [time(15, 50)]
    assert T.after_market_close(None, 15).times(d) == [time(16, 15)]


def test_half_day_close():
    d = date(2024, 11, 29)                            # the day after Thanksgiving, closes at 13:00
    assert cal.is_half_day(d)
    assert T.before_market_close(None, 10).times(d) == [time(12, 50)]
    assert T.after_market_close(None, 0).times(d) == [time(13, 0)]


def test_every_interval_floor():
    times = T.every(timedelta(minutes=1)).times(date(2024, 7, 2))
    assert len(times) == 48 and times[:2] == [time(0, 0), time(0, 30)]
    assert len(T.every(timedelta(hours=6)).times(date(2024, 7, 2))) == 4


def test_schedule_on_signatures():
    s = ScheduleManager()
    ev = s.on(R.every_day(), T.at(9, 0), lambda: None)
    named = s.on("name", R.every_day(), T.at(9, 0), lambda: None)
    assert named.name == "name" and ev.seq == 0 and named.seq == 1
    with pytest.raises(TypeError):
        s.on(R.every_day(), lambda: None)


def test_engine_fires_on_rule_days(runner):
    code = """
class S(QCAlgorithm):
    def initialize(self):
        self.days = []
        self.schedule.on(self.date_rules.month_start(), self.time_rules.before_market_close(None, 10), self.hit)
        self.schedule.on(self.date_rules.every(DayOfWeek.WEDNESDAY), self.time_rules.at(12, 0), self.hit)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.every(timedelta(minutes=5)), self.tick)
        self.ticks = 0
    def hit(self):
        self.days.append(str(self.time))
    def tick(self):
        self.ticks += 1
    def on_end_of_algorithm(self):
        self.object_store.save("days.json", json.dumps({"days": self.days, "ticks": self.ticks}))
"""
    r, out = runner(code, date(2024, 11, 25), date(2024, 12, 4))
    assert r.status == "completed", r.error
    got = out.json("days.json")
    assert got["days"] == ["2024-11-27 12:00:00", "2024-12-02 15:50:00", "2024-12-04 12:00:00"]
    assert got["ticks"] == 48 * len(cal.sessions_between(date(2024, 11, 25), date(2024, 12, 4)))
    assert "under 30 minutes" in out.log()
