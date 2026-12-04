"""System > Pipeline, the Tonight tab: the scheduled jobs, one night's calls on a timeline, that night's steps and the watchdog.

    GET  /api/pipeline?night=YYYY-MM-DD      one night (a weekday, US Eastern; default: tonight after 16:00, else the night before)

The schedule comes from quantlab/jobs/schedule.py (the code that creates the Cloud Scheduler jobs), not from Cloud Scheduler itself:
an expected call with no task_calls row (core/task_calls.py) is "missed" (no call received), which is also how a paused job shows.
Nights before the first recorded call are "unrecorded". The steps come from job_runs: night X updates the data through X's close
(product data, as_of = X) and does everything else for the grading day D = next session after X.
The Records tab is GET /api/runs (runs.py).
"""
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, HTTPException

from quantlab.core import NY

JOBS = (
    {"name": "quantlab-daily", "task": "daily", "path": "/tasks/daily/start",
     "about": "The daily pipeline: data, checks, features, result files, paper", "when": "Every 30 min, 17:00–22:30"},
    {"name": "quantlab-watchdog", "task": "watchdog", "path": "/tasks/watchdog",
     "about": "Deadline check: every live strategy has its result file; emails Allen if not", "when": "21:30"},
)
MATCH_BEFORE, MATCH_AFTER = timedelta(minutes=2), timedelta(minutes=10)   # a call this close to an expected time is that call
GRACE = timedelta(minutes=3)              # an expected call not yet seen this soon after its time is still "due", not missed
NO_ANSWER = timedelta(minutes=65)         # a run still "running" after this was cut off (the service's request timeout is 60 min)
NIGHTS = 10                               # nights in the jobs table
NIGHT_START = time(16)                     # a night's calls: 16:00 of X (the close) to 16:00 of the next weekday


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/pipeline")
    def pipeline(night: date | None = None):
        from quantlab.core import task_calls
        from quantlab.data.calendar import next_session
        from quantlab.jobs import schedule
        from quantlab.live import outputs, paper

        now = p.now().astimezone(NY)
        tonight = default_night(now)
        night = night or tonight
        if night.weekday() > 4:
            raise HTTPException(400, f"{night} is not a weekday: the jobs run Monday to Friday")
        if night > tonight:
            raise HTTPException(400, f"{night} has not started yet")
        crons = {"daily": schedule.DAILY_CRON, "watchdog": schedule.WATCHDOG_CRON}
        nights = [tonight]
        while len(nights) < NIGHTS:
            nights.append(prev_weekday(nights[-1]))
        first_night = min(nights[-1], night)
        grading = next_session(night)
        with connect() as conn:
            calls = task_calls.between(conn, _night_start(first_night), _night_end(tonight))
            first_call = task_calls.first_called_at(conn)
            run_rows = conn.execute(
                "select run_id, product, as_of, model_version, status, attempt, started_at, finished_at, error_kind, "
                "left(error, 300) as error from job_runs "
                "where (product = 'data' and as_of = %s) or (product <> 'data' and as_of = %s) order by started_at",
                (night, grading)).fetchall()
            records = conn.execute("select count(*) as n from job_runs").fetchone()["n"]

        by_night: dict[date, list] = {}
        for c in calls:
            by_night.setdefault(night_of(c["called_at"]), []).append(c)
        shown = by_night.get(night, [])
        ticks, others = [], [c for c in shown]
        for job in JOBS:
            for t in schedule.times_on(crons[job["task"]], night):
                call = _match(others, job["task"], t)
                if call is not None:
                    others.remove(call)
                ticks.append({"job": job["name"], "task": job["task"], "at": t,
                              "state": _tick_state(job["task"], t, call, now, first_call),
                              "call": _call(call, now) if call else None})
        jobs = []
        for job in JOBS:
            cron = crons[job["task"]]
            last = next((c for c in reversed(calls) if c["task"] == job["task"]), None)
            jobs.append({**job, "cron": cron, "per_night": len(schedule.times_on(cron, night)),
                         "next": schedule.next_run(cron, now), "last": _call(last, now) if last else None,
                         "nights": [{"night": n, "state": _night_state(job["task"], n, by_night.get(n, []), cron, now, first_call)}
                                    for n in reversed(nights)]})
        strategies = [s.id for s in outputs.output_strategies(p.strategies_root)]
        papers = [s.id for s in paper.paper_strategies(p.strategies_root)]
        watch = [c for c in shown if c["task"] == "watchdog"]
        return {
            "now": now, "tonight": tonight, "records": records, "jobs": jobs,
            "night": {"day": night, "grading_day": grading, "data_day": night,
                      "prev": prev_weekday(night), "next": next_weekday(night) if night < tonight else None},
            "ticks": ticks, "others": [_call(c, now) for c in others],
            "runs": [_run(r) for r in run_rows],
            "steps": steps(run_rows, strategies, papers),
            "watchdog": _call(watch[-1], now) if watch else None,
            "strategies": strategies, "paper": papers,
        }

    return router


def default_night(now: datetime) -> date:
    """Tonight once the first call is near (16:00 on a weekday), else the last weekday before today."""
    today = now.date()
    if today.weekday() <= 4 and now.time() >= time(16):
        return today
    return prev_weekday(today)


def prev_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() > 4:
        d -= timedelta(days=1)
    return d


def next_weekday(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() > 4:
        d += timedelta(days=1)
    return d


def _night_start(night: date) -> datetime:
    return datetime.combine(night, NIGHT_START, NY)


def _night_end(night: date) -> datetime:
    return datetime.combine(next_weekday(night), NIGHT_START, NY)


def night_of(t: datetime) -> date:
    """The night a call belongs to: the data day it works on. A call before the close (16:00) on a weekday, or on a weekend,
    belongs to the last weekday's night: a manual call at 11:00 reruns last night's work (2026-12-03: such a call showed on no night)."""
    t = t.astimezone(NY)
    d = t.date()
    if d.weekday() <= 4 and t.time() >= NIGHT_START:
        return d
    return prev_weekday(d)


def _match(calls, task, at):
    """The first scheduler call of task close to the expected time at."""
    return next((c for c in calls if c["task"] == task and c["source"] == "scheduler"
                 and at - MATCH_BEFORE <= c["called_at"] <= at + MATCH_AFTER), None)


def call_state(call, now) -> str:
    """What a call did, in the timeline's words. daily: ran (did work) | nothing (nothing left) | busy | waiting (data not ready) |
    running | failed; watchdog: ok | problems | running | failed."""
    s = call["state"]
    if s == "running":
        return "failed" if now - call["called_at"] > NO_ANSWER else "running"
    if s in ("failed", "error"):
        return "failed"
    if call["task"] == "watchdog":
        return s
    if s == "done":
        did = [x for x in (call["detail"] or {}).get("steps", []) if x.get("state") != "skipped"]
        return "ran" if did else "nothing"
    return s                                               # busy | waiting


def _tick_state(task, at, call, now, first_call) -> str:
    if call is not None:
        return call_state(call, now)
    if at + GRACE > now:
        return "upcoming"
    if first_call is None or at < first_call:
        return "unrecorded"
    return "missed"


def _night_state(task, night, calls, cron, now, first_call) -> str:
    """One square of "last 10 nights": ok | problems (watchdog found some) | failed | missed | running | unrecorded | upcoming."""
    from quantlab.jobs import schedule
    expected = schedule.times_on(cron, night)
    if expected and expected[0] + GRACE > now:
        return "upcoming"
    states = [call_state(c, now) for c in calls if c["task"] == task]
    if not states:
        # unrecorded: the night's expected calls came before calls were kept (as the timeline judges each one, _tick_state)
        last = expected[-1] if expected else _night_end(night)
        return "unrecorded" if first_call is None or last < first_call else "missed"
    if task == "watchdog":
        return states[-1] if states[-1] in ("ok", "problems", "running") else "failed"
    if any(s in ("ran", "nothing") for s in states):
        return "ok"
    over = expected[-1] + GRACE <= now
    return "failed" if over else "running"


def _call(c, now) -> dict:
    detail = c["detail"] or {}
    out = {"call_id": str(c["call_id"]), "task": c["task"], "source": c["source"], "called_at": _ny(c["called_at"]),
           "finished_at": _ny(c["finished_at"]), "as_of": c["as_of"], "http_status": c["http_status"], "raw_state": c["state"],
           "state": call_state(c, now), "steps": detail.get("steps") or [], "problems": detail.get("problems"),
           "error": detail.get("error")}
    if c["finished_at"]:
        out["seconds"] = round((c["finished_at"] - c["called_at"]).total_seconds(), 1)
    return out


def _run(r) -> dict:
    return {**r, "run_id": str(r["run_id"]), "started_at": _ny(r["started_at"]), "finished_at": _ny(r["finished_at"])}


def _ny(t):
    """Times go out in US Eastern, whatever the database session's time zone."""
    return t.astimezone(NY) if t else t


def steps(rows, strategies, papers) -> list[dict]:
    """The night's five steps from its job_runs rows (oldest first). status: succeeded | failed | running | waiting | none."""
    def latest(product):
        mine = [r for r in rows if r["product"] == product]
        return mine[-1] if mine else None

    def span(rs):
        rs = [r for r in rs if r]
        if not rs:
            return {"from": None, "to": None}
        ends = [r["finished_at"] for r in rs if r["finished_at"]]
        return {"from": _ny(min(r["started_at"] for r in rs)), "to": _ny(max(ends)) if ends and len(ends) == len(rs) else None}

    def status(r):
        if r is None:
            return "none"
        if r["status"] == "failed" and r["error_kind"] == "data_not_ready":
            return "waiting"
        return r["status"]

    data = latest("data")
    checks = "none"
    if data is not None:
        checks = {"succeeded": "passed", "running": "running"}.get(data["status"], "none")
        if data["status"] == "failed" and data["error_kind"] == "data_check_failed":
            checks = "failed"
    feats = latest("features")
    results = [latest(s) for s in strategies]
    papers_runs = [latest(f"paper:{s}") for s in papers]
    attempts = lambda product: sum(1 for r in rows if r["product"] == product)   # noqa: E731

    def group(rs, names):
        done = sum(1 for r in rs if r and r["status"] == "succeeded")
        if not names:
            return "off"
        if done == len(names):
            return "succeeded"
        if any(r and r["status"] == "running" for r in rs):
            return "running"
        if any(r and r["status"] == "failed" for r in rs):
            return "failed"
        return "none"

    def item(name, r):
        return {"id": name.removeprefix("paper:"), "status": status(r), "finished_at": _ny(r["finished_at"]) if r else None,
                "error": r["error"] if r and r["status"] == "failed" else None}

    def step(key, state, when, products, last):
        """Every step has the same keys. items: one per strategy (results, paper); attempts: run records of the step's products."""
        items = [item(name, r) for name, r in zip(products, last, strict=True)] if key in ("results", "paper") else []
        failed = next((i["error"] for i in (items or [item(key, last[0])]) if i["error"]), None) if last else None
        return {"key": key, "status": state, "span": when, "attempts": sum(attempts(p) for p in products),
                "done": sum(1 for r in last if r and r["status"] == "succeeded"), "of": len(products), "items": items, "error": failed}

    return [
        step("data", status(data), span([data]), ["data"], [data]),
        step("checks", checks, {"from": _ny(data["finished_at"]) if data else None, "to": None}, [], []),
        step("features", status(feats), span([feats]), ["features"], [feats]),
        step("results", group(results, strategies), span(results), strategies, results),
        step("paper", group(papers_runs, papers), span(papers_runs), [f"paper:{p}" for p in papers], papers_runs),
    ]
