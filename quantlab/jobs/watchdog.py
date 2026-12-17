"""Deadline check: does every live strategy have its result file for the next grading day.

Cloud Scheduler calls /tasks/watchdog at 21:30 US Eastern on weekdays (quantlab/jobs/schedule.py, scripts/scheduler.sh).
Readers of the results pick them up after that, so a file still missing by then needs a human.
Each problem logs one alert line (alerts.fire("deadline", ...)), and the "quant-lab: pipeline alert" policy emails Allen.
"""
from datetime import datetime

from quantlab.core.log import log
from quantlab.data.calendar import grading_day, prev_session
from quantlab.live import outputs

from . import alerts
from .daily import NO_MODEL


def check(deps, now: datetime | None = None) -> list[str]:
    """Returns a list of problems (empty = fine); each problem also fires one alert. One problem per live strategy
    (deps.output_strategies) that has no results/<id>/<grading day>.json yet, with the reason from the run records."""
    now = now or deps.now()
    as_of = grading_day(now)
    problems = []
    for s in deps.output_strategies():
        if deps.has_result(s, as_of):
            continue
        last = deps.runs.last_run(s.id, as_of, getattr(s, "version", None) or NO_MODEL)
        why = (f"last run: {last['status']} {last['error_kind'] or ''} {last['error'] or ''}".rstrip()
               if last else _upstream(deps.runs, as_of))
        problems.append(f"{s.id}: no result for {as_of} yet ({outputs.path(s.id, as_of)}). {why}")
    for p in problems:
        alerts.fire("deadline", p)
    log("jobs.watchdog.done", severity="ERROR" if problems else "INFO", as_of=as_of, problems=problems)
    return problems


def _upstream(book, as_of) -> str:
    """The strategy never ran for this day: most likely stuck at the earlier data or features step; include that step's
    latest state."""
    for product, day, what in (("data", prev_session(as_of), "the data update"), ("features", as_of, "the features table")):
        last = book.last_run(product, day, NO_MODEL)     # no record: maybe done by hand or skipped; check the next step
        if last is not None and last["status"] != "succeeded":
            return f"stuck at {what}: {last['status']} {last['error_kind'] or ''} {last['error'] or ''}".rstrip()
    return "has not started yet"
