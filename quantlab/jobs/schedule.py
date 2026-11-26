"""When the daily pipeline runs, and which days need a manual rerun after the data is stuck. Used by the console's "data stuck" card and ql data blocked.

The schedule lives in GitHub Actions (.github/workflows/daily.yml); a copy of the cron is here (a test checks it against that file):
every 30 minutes from 17:00 US Eastern on weekdays, until 22:30 in winter time and 23:30 in summer time. Each run rates grading_day(that moment), i.e. the next trading day.

After it is stuck:
- Once released (judged, FMP complete) the next scheduled run retries the data update and rates the next trading day at that time.
- Rating days before it that were not published are not backfilled by the schedule and need a manual rerun (Actions -> daily -> Run workflow, enter the rating day).
  Go from latest to earliest: run the latest day first and the data is updated once to the day it needs; the data step is skipped for the earlier days, so FMP is not fetched twice.
  If you do not want to wait for the schedule, you can also start the manual runs now, from the latest day.
"""
from datetime import UTC, date, datetime, timedelta

from quantlab.core import NY, runs
from quantlab.data.calendar import grading_day, next_session, sessions_between
from quantlab.sweetvaluelab import store as grade_store
from quantlab.sweetvaluelab.watchdog import PRODUCTS_WITH_PRIMARY

DAILY_CRONS = ("0,30 22,23 * * 1-5", "0,30 0-3 * * 2-6")     # UTC, same as .github/workflows/daily.yml
ACTIONS_URL = "https://github.com/allenyan513/quant-lab/actions/workflows/daily.yml"
LOOKBACK_DAYS = 30                                             # look back at most this many days for unpublished rating days


def next_daily_run(now: datetime) -> datetime:
    """The time of the next scheduled call to /tasks/daily after now (including the minute of now), in US Eastern. GitHub's schedule is often late by a few minutes up to half an hour."""
    t = now.astimezone(UTC).replace(second=0, microsecond=0)
    if t < now:
        t += timedelta(minutes=1)
    for _ in range(8 * 24 * 60):                               # look at most 8 days ahead
        if any(_matches(c, t) for c in DAILY_CRONS):
            return t.astimezone(NY)
        t += timedelta(minutes=1)
    raise ValueError("no scheduled run within 8 days: is DAILY_CRONS wrong?")


def _matches(cron: str, t: datetime) -> bool:
    """Only understands the forms used in daily.yml: *, a,b, a-b. Day of week 0 = Sunday."""
    minute, hour, dom, month, dow = cron.split()
    return all(_field(spec, v) for spec, v in ((minute, t.minute), (hour, t.hour), (dom, t.day), (month, t.month),
                                               (dow, (t.weekday() + 1) % 7)))


def _field(spec: str, v: int) -> bool:
    for part in spec.split(","):
        if part == "*":
            return True
        lo, _, hi = part.partition("-")
        if int(lo) <= v <= int(hi or lo):
            return True
    return False


def unpublished(conn, now: datetime, products=PRODUCTS_WITH_PRIMARY) -> list[date]:
    """Up to grading_day(now), among strategies required to publish on time, the rating days that have a current version but are not yet published (latest to earliest).
    Starts from the trading day after the latest publication and looks back at most LOOKBACK_DAYS days."""
    last = grading_day(now)
    out: set[date] = set()
    for product in products:
        done = runs.latest_published(conn, product, "primary")
        first = next_session(done["as_of"]) if done else last - timedelta(days=LOOKBACK_DAYS)
        first = max(first, last - timedelta(days=LOOKBACK_DAYS))
        for d in sessions_between(first, last) if first <= last else []:
            primary = grade_store.primary_on(conn, product, d)
            if primary and not runs.published(conn, product, d, primary["model_version"]):
                out.add(d)
    return sorted(out, reverse=True)


def release_plan(conn, now: datetime) -> dict:
    """The plan after being stuck: next_run (next scheduled run, US Eastern), next_as_of (which day it rates),
    missed (unpublished rating days, latest to earliest), manual (those the schedule will not backfill and need a manual rerun, latest to earliest, which is the order to rerun them),  actions_url."""
    run = next_daily_run(now)
    nxt = grading_day(run)
    missed = unpublished(conn, now)
    return {"next_run": run, "next_as_of": nxt, "missed": missed, "manual": [d for d in missed if d < nxt],
            "actions_url": ACTIONS_URL}


def describe_release(plan: dict, pending: int = 0, needs_code: bool = False) -> str:
    """A paragraph for the command line to print. pending: number not yet judged; needs_code: checks that need a code change to release."""
    run = f"{plan['next_run']:%m-%d %H:%M} (New York)"
    if needs_code:
        lines = ["When it takes effect: one check needs a code fix; once it is merged into main, the next scheduled run lets it through."]
    elif pending:
        lines = [f"When it takes effect: {pending} item(s) still need a verdict; after that the next scheduled run (about {run}) lets it through and grades {plan['next_as_of']}."]
    else:
        lines = [f"When it takes effect: the next scheduled run retries at about {run} and then grades {plan['next_as_of']} (GitHub schedules often run minutes to half an hour late)."]
    if plan["manual"]:
        order = " -> ".join(str(d) for d in plan["manual"])
        lines.append(f"The schedule will not backfill these grading days; once released, rerun them by hand (Actions -> daily -> Run workflow, one grading day at a time, "
                     f"in this order): {order}. The latest day runs first and fetches all the data; the earlier days skip the data step. {plan['actions_url']}")
    return "\n".join(lines)
