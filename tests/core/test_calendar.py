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


def test_the_table_matches_exchange_calendars_day_by_day():
    """The functions answer from nyse_calendar.json without exchange_calendars (issue #268); it must say exactly what the library says.
    Fails after upgrading exchange_calendars if the library changed: regenerate with `uv run python -m quantlab.data.calendar`."""
    import exchange_calendars as xcals
    import pandas as pd
    first, last, _, _ = cal._table()
    lib = xcals.get_calendar("XNYS", start=first.isoformat(), end=last.isoformat())
    sessions = [t.date() for t in lib.sessions]
    assert cal.sessions_between(first, last) == sessions
    early = {t.date() for t in pd.DatetimeIndex(lib.early_closes).tz_localize(None)}
    assert {d for d in sessions if cal.is_half_day(d)} == early
    for d in (date(2001, 9, 10), date(2012, 10, 26), date(2026, 12, 24), date(2029, 12, 31)):   # around 9/11, Sandy, a half day, near the end
        assert cal.next_session(d) == lib.date_to_session(pd.Timestamp(d) + pd.Timedelta(days=1), direction="next").date()
        assert cal.prev_session(d) == lib.date_to_session(pd.Timestamp(d) - pd.Timedelta(days=1), direction="previous").date()


def test_the_table_reaches_at_least_two_years_ahead():
    """Past the table the functions fall back to exchange_calendars, whose own default end is about a year ahead. Regenerate well before then."""
    _, last, _, _ = cal._table()
    assert (last - date.today()).days > 730  # noqa: DTZ011 -- about the real today on purpose, "regenerate: uv run python -m quantlab.data.calendar <a later last date>"


def test_answers_need_no_pandas():
    import subprocess
    import sys
    code = ("import sys; from datetime import date; from quantlab.data import calendar as c; "
            "c.grading_day(); c.sessions_between(date(2026, 1, 1), date(2026, 3, 1)); "
            "print(sorted({'pandas', 'numpy', 'exchange_calendars'} & set(sys.modules)))")
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip() == "[]"
