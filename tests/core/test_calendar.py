"""Calendar."""
from datetime import date, datetime

import pytest

from quantlab.core import NY
from quantlab.data import calendar as cal


def test_sessions_and_holidays():
    assert cal.is_session(date(2024, 7, 3)) and not cal.is_session(date(2024, 7, 4))        # Independence Day
    assert not cal.is_session(date(2024, 7, 6))                                             # Saturday
    assert cal.next_session(date(2024, 7, 3)) == date(2024, 7, 5)
    assert cal.prev_session(date(2024, 7, 5)) == date(2024, 7, 3)
    assert cal.next_session(date(2024, 7, 5)) == date(2024, 7, 8)                           # Friday -> Monday
    assert cal.sessions_between(date(2024, 7, 1), date(2024, 7, 8)) == [
        date(2024, 7, 1), date(2024, 7, 2), date(2024, 7, 3), date(2024, 7, 5), date(2024, 7, 8)]
    assert cal.sessions_between(date(2024, 7, 8), date(2024, 7, 1)) == []


def test_half_days():
    assert cal.is_half_day(date(2024, 7, 3)) and cal.close_time(date(2024, 7, 3)).hour == 13
    assert not cal.is_half_day(date(2024, 7, 2)) and cal.close_time(date(2024, 7, 2)).hour == 16


@pytest.mark.parametrize("now, expected", [
    (datetime(2026, 11, 20, 18, 30), date(2026, 11, 23)),      # after Friday's close -> next Monday
    (datetime(2026, 11, 20, 8, 0), date(2026, 11, 20)),        # trading day before the open -> today
    (datetime(2026, 11, 20, 12, 0), date(2026, 11, 20)),       # during the session -> today
    (datetime(2026, 11, 20, 16, 0), date(2026, 11, 23)),       # exactly at the close -> the next one
    (datetime(2026, 11, 21, 10, 0), date(2026, 11, 23)),       # Saturday
    (datetime(2026, 11, 25, 19, 0), date(2026, 11, 27)),       # after the close the day before Thanksgiving -> after Thanksgiving
    (datetime(2026, 11, 26, 10, 0), date(2026, 11, 27)),       # Thanksgiving day
    (datetime(2026, 11, 27, 13, 30), date(2026, 11, 30)),      # half-day session already closed at 13:00 -> next Monday
    (datetime(2026, 11, 27, 12, 30), date(2026, 11, 27)),      # half-day session not closed yet -> today
])
def test_grading_day(now, expected):
    assert cal.grading_day(now) == expected
    assert cal.grading_day(now.replace(tzinfo=NY)) == expected


def test_grading_day_converts_other_time_zones():
    from datetime import UTC
    assert cal.grading_day(datetime(2026, 11, 20, 23, 30, tzinfo=UTC)) == date(2026, 11, 23)   # 18:30 US Eastern
