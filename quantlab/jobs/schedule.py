"""When the daily pipeline runs, and which days need a manual rerun after the data is stuck. Used by the console's "data stuck" card and ql data blocked.

The schedule lives in GitHub Actions (.github/workflows/daily.yml); a copy of the cron is here (a test checks it against that file):
every 30 minutes from 17:00 US Eastern on weekdays, until 22:30 in winter time and 23:30 in summer time. Each run does grading_day(that moment), i.e. the next trading day.

After it is stuck:
- Once released (judged, FMP complete) the next scheduled run retries the data update and does the next trading day at that time.
- Grading days before it on which a live strategy has no result file (results/<id>/<date>.json) are not backfilled by the schedule
  and need a manual rerun (Actions -> daily -> Run workflow, enter the grading day).
  Go from latest to earliest: run the latest day first and the data is updated once to the day it needs; the data step is skipped for the earlier days, so FMP is not fetched twice.
  If you do not want to wait for the schedule, you can also start the manual runs now, from the latest day.
"""
from datetime import UTC, date, datetime, timedelta

from quantlab import outputs
from quantlab.core import NY
from quantlab.data.calendar import grading_day, next_session, sessions_between

DAILY_CRONS = ("0,30 22,23 * * 1-5", "0,30 0-3 * * 2-6")     # UTC, same as .github/workflows/daily.yml
ACTIONS_URL = "https://github.com/allenyan513/quant-lab/actions/workflows/daily.yml"
LOOKBACK_DAYS = 30                                             # look back at most this many days for grading days without results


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


def missing_results(root, now: datetime, strategies=None) -> list[date]:
    """Up to grading_day(now), the grading days on which some live strategy has no result file (latest to earliest).
    Per strategy it starts from the trading day after its latest result (results/<id>/index.json) and looks back at most
    LOOKBACK_DAYS days; a strategy that has never written a result is not counted (it has not started yet)."""
    last = grading_day(now)
    out: set[date] = set()
    for s in outputs.live_strategies() if strategies is None else strategies:
        index = outputs.read_index(root, s.id)
        if not index or not index.get("latest"):
            continue
        first = max(next_session(date.fromisoformat(index["latest"])), last - timedelta(days=LOOKBACK_DAYS))
        have = set(index.get("days") or [])
        for d in sessions_between(first, last) if first <= last else []:
            if d.isoformat() not in have and not outputs.exists(root, s.id, d):
                out.add(d)
    return sorted(out, reverse=True)


def release_plan(root, now: datetime, strategies=None) -> dict:
    """The plan after being stuck: next_run (next scheduled run, US Eastern), next_as_of (which day it does),
    missed (grading days without results, latest to earliest), manual (those the schedule will not backfill and need a manual rerun,
    latest to earliest, which is the order to rerun them), actions_url. root = the data directory (results/ under it)."""
    run = next_daily_run(now)
    nxt = grading_day(run)
    missed = missing_results(root, now, strategies)
    return {"next_run": run, "next_as_of": nxt, "missed": missed, "manual": [d for d in missed if d < nxt],
            "actions_url": ACTIONS_URL}


def describe_release(plan: dict, pending: int = 0, needs_code: bool = False) -> str:
    """A paragraph for the command line to print. pending: number not yet judged; needs_code: checks that need a code change to release."""
    run = f"{plan['next_run']:%m-%d %H:%M} (New York)"
    if needs_code:
        lines = ["When it takes effect: one check needs a code fix; once it is merged into main, the next scheduled run lets it through."]
    elif pending:
        lines = [f"When it takes effect: {pending} item(s) still need a verdict; after that the next scheduled run (about {run}) lets it through and does {plan['next_as_of']}."]
    else:
        lines = [f"When it takes effect: the next scheduled run retries at about {run} and then does {plan['next_as_of']} (GitHub schedules often run minutes to half an hour late)."]
    if plan["manual"]:
        order = " -> ".join(str(d) for d in plan["manual"])
        lines.append(f"The schedule will not backfill these grading days; once released, rerun them by hand (Actions -> daily -> Run workflow, one grading day at a time, "
                     f"in this order): {order}. The latest day runs first and fetches all the data; the earlier days skip the data step. {plan['actions_url']}")
    return "\n".join(lines)
