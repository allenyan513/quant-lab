"""Deadline check: does every live strategy have its result file for the next grading day.

GitHub Actions calls /tasks/watchdog every night at 02:30 UTC (21:30 US Eastern in winter) (.github/workflows/daily.yml).
Readers of the results (for example sweetvaluelab.com) pick them up after that, so a file still missing by then needs a human.
Each problem logs one alert line (alerts.fire("deadline", ...)); when there are problems that Actions run fails and GitHub sends an email.
"""
from datetime import datetime

from quantlab import outputs
from quantlab.core import db, runs
from quantlab.core.log import log
from quantlab.data.calendar import grading_day, prev_session

from . import alerts
from .daily import NO_MODEL


def check(deps, now: datetime | None = None) -> list[str]:
    """Returns a list of problems (empty = fine); each problem also fires one alert. One problem per live strategy
    (deps.live_strategies) that has no results/<id>/<grading day>.json yet, with the reason from the run records;
    and one if sql/ has migrations the database hasn't run (they are run by hand, so this is the reminder)."""
    now = now or deps.now()
    as_of = grading_day(now)
    problems = []
    with deps.connect() as conn:
        missing = db.pending(conn)
        if missing:   # migrations are run by hand (ql db migrate); code that needs one fails until it is run
            problems.append(f"database migrations not run yet: {missing}. Run QUANTLAB_ENV_FILE=.env.prod uv run ql db migrate")
        for s in deps.live_strategies():
            if deps.has_result(s, as_of):
                continue
            last = runs.last_run(conn, s.id, as_of, getattr(s, "version", None) or NO_MODEL)
            why = (f"last run: {last['status']} {last['error_kind'] or ''} {last['error'] or ''}".rstrip()
                   if last else _upstream(conn, as_of))
            problems.append(f"{s.id}: no result for {as_of} yet ({outputs.path(s.id, as_of)}). {why}")
    for p in problems:
        alerts.fire("deadline", p)
    log("jobs.watchdog.done", severity="ERROR" if problems else "INFO", as_of=as_of, problems=problems)
    return problems


def _upstream(conn, as_of) -> str:
    """The strategy never ran for this day: most likely stuck at the earlier data or features step; include that step's
    latest state."""
    for product, day, what in (("data", prev_session(as_of), "the data update"), ("features", as_of, "the features table")):
        last = runs.last_run(conn, product, day, NO_MODEL)     # no record: maybe done by hand or skipped; check the next step
        if last is not None and last["status"] != "succeeded":
            return f"stuck at {what}: {last['status']} {last['error_kind'] or ''} {last['error'] or ''}".rstrip()
    return "has not started yet"
