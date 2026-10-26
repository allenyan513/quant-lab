import pandas as pd
import pytest

from qf import Calendar


def test_known_days(data):
    cal = data.calendar
    assert cal.first == pd.Timestamp("2015-01-02")
    assert not cal.is_session("2025-12-25")              # Christmas
    assert not cal.is_session("2026-01-31")              # a Saturday
    assert cal.is_session("2026-01-30")


def test_month_and_week_ends(data):
    cal = data.calendar
    ends = cal.month_ends("2026-01-01", "2026-09-30")
    assert ends[0] == pd.Timestamp("2026-01-30")         # P10's Apple example: Jan's last session
    assert ends[-1] == pd.Timestamp("2026-09-30")
    assert len(ends) == 9
    assert cal.week_ends("2025-12-22", "2026-01-02").tolist() == [pd.Timestamp("2025-12-26"),
                                                                  pd.Timestamp("2026-01-02")]


def test_offsets(data):
    cal = data.calendar
    assert cal.on_or_after("2026-01-31") == pd.Timestamp("2026-02-02")
    assert cal.offset("2026-01-29", 2) == pd.Timestamp("2026-02-02")
    assert cal.offset("2026-02-02", -2) == pd.Timestamp("2026-01-29")
    with pytest.raises(KeyError):
        cal.offset("2026-01-31", 1)                      # not a session


def test_incomplete_last_month_is_not_a_month_end():
    cal = Calendar(pd.bdate_range("2026-09-01", "2026-10-21"))
    assert cal.month_ends()[-1] == pd.Timestamp("2026-09-30")
