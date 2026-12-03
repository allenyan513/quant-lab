"""The schedule of the daily pipeline: the moment of the next run; what is said after being stuck. The crons in quantlab/jobs/schedule.py are
the only copy: scripts/scheduler.sh reads them when it creates the Cloud Scheduler jobs."""
from datetime import date, datetime

from quantlab.core import NY
from quantlab.core.settings import REPO
from quantlab.jobs.schedule import DAILY_CRON, TIME_ZONE, WATCHDOG_CRON, describe_release, next_daily_run


def test_the_scheduler_script_takes_the_crons_from_here():
    text = (REPO / "scripts" / "scheduler.sh").read_text()
    for name in ("DAILY_CRON", "WATCHDOG_CRON", "TIME_ZONE"):
        assert f"schedule.{name}" in text, f"scripts/scheduler.sh must read {name} from quantlab/jobs/schedule.py"
    assert TIME_ZONE == "America/New_York" and DAILY_CRON.split()[1] == "17-22" and WATCHDOG_CRON.startswith("30 21 ")


def at(*args) -> datetime:
    return datetime(*args, tzinfo=NY)


def test_next_daily_run():
    # winter time (US Eastern = UTC-5): weekdays 17:00-22:30 every 30 minutes
    assert next_daily_run(at(2026, 11, 25, 9, 0)) == at(2026, 11, 25, 17, 0)        # Wednesday morning -> 17:00 that day
    assert next_daily_run(at(2026, 11, 25, 17, 0)) == at(2026, 11, 25, 17, 0)       # just in time
    assert next_daily_run(at(2026, 11, 25, 17, 10)) == at(2026, 11, 25, 17, 30)
    assert next_daily_run(at(2026, 11, 25, 22, 40)) == at(2026, 11, 26, 17, 0)      # past the last run of that day
    assert next_daily_run(at(2026, 11, 27, 22, 30)) == at(2026, 11, 27, 22, 30)     # Friday night (UTC is Saturday)
    assert next_daily_run(at(2026, 11, 28, 10, 0)) == at(2026, 11, 30, 17, 0)       # Saturday -> Monday
    # summer time: the scheduler runs in US Eastern time, so still from 17:00
    assert next_daily_run(at(2026, 7, 8, 12, 0)) == at(2026, 7, 8, 17, 0)


def test_describe_release():
    plan = {"next_run": at(2026, 11, 25, 17, 0), "next_as_of": date(2026, 11, 26), "missed": [date(2026, 11, 25), date(2026, 11, 24)],
            "manual": [date(2026, 11, 25), date(2026, 11, 24)],
            "manual_commands": ["ql admin job start daily --as-of 2026-11-25", "ql admin job start daily --as-of 2026-11-24"]}
    text = describe_release(plan)
    assert "11-25 17:00" in text and "2026-11-26" in text and "2026-11-25 -> 2026-11-24" in text
    assert "ql admin job start daily --as-of 2026-11-24" in text
    assert "2 item(s) still need a verdict" in describe_release(plan, pending=2)
    assert "needs a code fix" in describe_release({**plan, "manual": []}, needs_code=True)
    assert "rerun them by hand" not in describe_release({**plan, "manual": []})
