"""Endpoints on the api-quant-lab service that trigger jobs. All need the token QUANTLAB_API_TOKEN.
Cloud Scheduler calls them on a schedule (2026-11-27, replacing GitHub Actions; scripts/scheduler.sh, quantlab/jobs/schedule.py).

    POST /tasks/daily/start?as_of=                            start the daily pipeline and return 202 at once (what the scheduler calls; jobs/start.py)
    POST /tasks/daily?as_of=                                  run the daily pipeline once, returns when done
                                                              (other query parameters, such as the old product=, are ignored)
    POST /tasks/watchdog                                      deadline check: every live strategy has its result file
    POST /tasks/rollback?version=                             point the data directory back to an old version (holding the pipeline lock)

Every call to /daily/start, /daily and /watchdog is recorded in task_calls (core/task_calls.py): who called (Cloud Scheduler or
manual), when, and how it ended, so System > Pipeline can draw the night's calls. /daily/start passes its record on to /daily as call=.

The return value is JSON with HTTP 200 (bad arguments give 400; /daily/start gives 202). "alerts" in it are the alerts sent during this request;
each alert is also one log line (jobs/alerts.py), and a Cloud Monitoring alert on those lines emails Allen (scripts/scheduler.sh).

/tasks/daily is synchronous: the request hangs as long as the pipeline runs (the service's request timeout is 60 minutes).
Cloud Run only gives CPU while there is a request, so it cannot return first and run in the background: /daily/start keeps the run inside a
second request to /tasks/daily instead (jobs/start.py). Not finishing is fine: the next call continues with the step that was not done.
"""
import sys
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from ..core import task_calls
from . import alerts


def build(settings, deps_factory=None, starter=None) -> APIRouter:
    """deps_factory: () -> daily.Deps. Default steps.real_deps(settings); tests pass fakes.
    starter: (url, authorization, as_of, call) -> dict, how /daily/start starts the run. Default jobs.start.start; tests pass a fake."""
    router = APIRouter(prefix="/tasks")

    def deps():
        if deps_factory is not None:
            return deps_factory()
        from .steps import real_deps  # lazy: loads pandas
        return real_deps(settings)

    @router.post("/daily/start", status_code=202)
    def daily_start(request: Request, as_of: date | None = None, authorization: str | None = Header(None),
                    user_agent: str | None = Header(None)):
        """Start the pipeline in a second request to this service and return at once (Cloud Scheduler waits at most 30 minutes)."""
        from .start import start  # lazy: loads httpx
        connect = deps().connect
        call = task_calls.begin(connect, "daily", task_calls.source_of(user_agent), as_of)
        url = str(request.base_url)
        proto = request.headers.get("x-forwarded-proto")      # Cloud Run serves https but talks http to the container: call it back as https
        if proto and url.startswith("http://"):
            url = f"{proto}://{url.removeprefix('http://')}"
        out = (starter or start)(url, authorization, as_of, call)
        if out["started"]:
            task_calls.answered(connect, call, 202)
            return {"started": True, "as_of": as_of}
        # the service answered within seconds: nothing to do (done / busy / waiting), or an error, passed on as it came
        task_calls.answered(connect, call, out["status"])
        return JSONResponse(out["body"] if isinstance(out["body"], dict) else {"detail": out["body"]},
                            status_code=200 if out["status"] == 200 else out["status"])

    @router.post("/daily")
    def daily(as_of: date | None = None, call: UUID | None = None, user_agent: str | None = Header(None)):
        from .daily import run  # lazy: loads psycopg
        d = deps()
        if call is None:                                # called directly, not through /daily/start: its own record
            call = task_calls.begin(d.connect, "daily", task_calls.source_of(user_agent), as_of)
        with alerts.capture() as fired:
            try:
                out = run(d, as_of=as_of)
            except ValueError as e:                     # e.g. as_of is not a trading day
                task_calls.end(d.connect, call, "error", 400, {"error": str(e)})
                raise HTTPException(400, str(e)) from None
            except Exception as e:
                task_calls.end(d.connect, call, "error", 500, {"error": f"{type(e).__name__}: {e}"})
                raise
        task_calls.end(d.connect, call, out.state, None,
                       {"data_day": out.data_day, "steps": out.steps, "seconds": out.seconds, "alerts": len(fired)})
        return {"as_of": out.as_of, "data_day": out.data_day, "state": out.state, "steps": out.steps,
                "seconds": out.seconds, "alerts": fired}

    @router.post("/watchdog")
    def watchdog(user_agent: str | None = Header(None)):
        from .watchdog import check  # lazy: loads psycopg
        d = deps()
        call = task_calls.begin(d.connect, "watchdog", task_calls.source_of(user_agent))
        with alerts.capture() as fired:
            try:
                problems = check(d)
            except Exception as e:
                task_calls.end(d.connect, call, "error", 500, {"error": f"{type(e).__name__}: {e}"})
                raise
        task_calls.end(d.connect, call, "problems" if problems else "ok", 200, {"problems": problems})
        return {"problems": problems, "alerts": fired}

    @router.post("/rollback")
    def rollback(version: str):
        from .rollback import rollback as roll_back  # lazy: loads psycopg
        d = deps()
        problem = roll_back(settings, version, connect=d.connect)
        if problem:
            print(problem, file=sys.stderr)
            raise HTTPException(409, "Not rolled back: the pipeline is running, or the version does not exist (see the service log)")
        return {"version": version}

    return router
