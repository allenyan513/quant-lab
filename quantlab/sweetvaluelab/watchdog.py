"""Deadline check: is everything that should be there by now there.

GitHub Actions calls /tasks/watchdog every night at 02:30 UTC (21:30 US Eastern in winter) (.github/workflows/daily.yml).
The website rebuilds its pages at 03:00 UTC, so anything not published by then needs a human. Each problem logs one
alert line (alerts.fire("deadline", ...)); when there are problems that Actions run fails and GitHub sends an email.
"""
from collections.abc import Sequence
from datetime import datetime

from quantlab.core import runs
from quantlab.core.log import log
from quantlab.data.calendar import grading_day, prev_session
from quantlab.jobs import alerts
from quantlab.sweetvaluelab import products as registry

# live strategies that must publish on time daily (needs_primary = True in the registry): report even with no
# current version
PRODUCTS_WITH_PRIMARY = tuple(p.key for p in registry.PRODUCTS.values() if p.needs_primary)


def check(deps, now: datetime | None = None, products: Sequence[str] | None = None) -> list[str]:
    """Returns a list of problems (empty = fine); each problem also fires one alert. Checks every strategy in the
    registry: one that **has a current version** that day is reported if it has not published (trial strategies too:
    someone must know when one stops); one with no current version that day is reported only if it must publish on
    time (PRODUCTS_WITH_PRIMARY)."""
    products = registry.keys() if products is None else products
    now = now or deps.now()
    as_of = grading_day(now)
    problems = []
    with deps.connect() as conn:
        for product in products:
            primary = [m for m in deps.on_day(conn, product, as_of) if m["role"] == "primary"]
            if not primary:
                if product in PRODUCTS_WITH_PRIMARY:
                    problems.append(f"{product}: no current version on {as_of} (ql versions release)")
                continue
            version = primary[0]["model_version"]
            if runs.published(conn, product, as_of, version):
                continue
            last = runs.last_run(conn, product, as_of, version)
            why = (f"last run: {last['status']} {last['error_kind'] or ''} {last['error'] or ''}".rstrip()
                   if last else _upstream(conn, as_of))
            problems.append(f"{product}: the current version {version} of {as_of} is not published yet. {why}")
    for p in problems:
        alerts.fire("deadline", p)
    log("jobs.watchdog.done", severity="ERROR" if problems else "INFO", as_of=as_of, problems=problems)
    return problems


def _upstream(conn, as_of) -> str:
    """The current version never ran: most likely stuck at the earlier data or features step; include that step's
    latest state."""
    for product, day, what in (("data", prev_session(as_of), "the data update"), ("features", as_of, "the features table")):
        last = runs.last_run(conn, product, day, "-")     # no record: maybe done by hand or skipped; check the next step
        if last is not None and last["status"] != "succeeded":
            return f"stuck at {what}: {last['status']} {last['error_kind'] or ''} {last['error'] or ''}".rstrip()
    return "has not started yet"
