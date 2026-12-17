"""Endpoints on the api-quant-lab service that trigger jobs. All need the token QUANTLAB_API_TOKEN.
Cloud Scheduler calls them on a schedule (2026-11-27, replacing GitHub Actions; scripts/scheduler.sh, quantlab/jobs/schedule.py).
The functions they call are the same ones `ql admin job ...` runs on a laptop (quantlab/jobs/).

    POST /tasks/daily/start?as_of=                            start the daily pipeline and return 202 at once (what the scheduler calls; start.py)
    POST /tasks/daily?as_of=                                  run the daily pipeline once, returns when done
                                                              (other query parameters, such as the old product=, are ignored)
    POST /tasks/watchdog                                      deadline check: every live strategy has its result file
    POST /tasks/rollback?version=                             point the data directory back to an old version (holding the pipeline lock)

The return value is JSON with HTTP 200 (bad arguments give 400; /daily/start gives 202). "alerts" in it are the alerts sent during this request;
each alert is also one log line (quantlab/jobs/alerts.py), and a Cloud Monitoring alert on those lines emails Allen (scripts/scheduler.sh).

/tasks/daily is synchronous: the request hangs as long as the pipeline runs (the service's request timeout is 60 minutes).
Cloud Run only gives CPU while there is a request, so it cannot return first and run in the background: /daily/start keeps the run inside a
second request to /tasks/daily instead (start.py). Not finishing is fine: the next call continues with the step that was not done.
"""
import sys
from datetime import date

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from quantlab.jobs import alerts


def build(settings, deps_factory=None, starter=None) -> APIRouter:
    """deps_factory: () -> daily.Deps. Default steps.real_deps(settings); tests pass fakes.
    starter: (url, authorization, as_of) -> dict, how /daily/start starts the run. Default start.start; tests pass a fake."""
    router = APIRouter(prefix="/tasks")

    def deps():
        if deps_factory is not None:
            return deps_factory()
        from quantlab.jobs.steps import real_deps  # lazy: loads pandas
        return real_deps(settings)

    @router.post("/daily/start", status_code=202)
    def daily_start(request: Request, as_of: date | None = None, authorization: str | None = Header(None)):
        """Start the pipeline in a second request to this service and return at once (Cloud Scheduler waits at most 30 minutes)."""
        from .start import start  # lazy: loads httpx
        url = str(request.base_url)
        proto = request.headers.get("x-forwarded-proto")      # Cloud Run serves https but talks http to the container: call it back as https
        if proto and url.startswith("http://"):
            url = f"{proto}://{url.removeprefix('http://')}"
        out = (starter or start)(url, authorization, as_of)
        if out["started"]:
            return {"started": True, "as_of": as_of}
        # the service answered within seconds: nothing to do (done / busy / waiting), or an error, passed on as it came
        return JSONResponse(out["body"] if isinstance(out["body"], dict) else {"detail": out["body"]},
                            status_code=200 if out["status"] == 200 else out["status"])

    @router.post("/daily")
    def daily(as_of: date | None = None):
        from quantlab.jobs.daily import run  # lazy: loads pandas
        with alerts.capture() as fired:
            try:
                out = run(deps(), as_of=as_of)
            except ValueError as e:                     # e.g. as_of is not a trading day
                raise HTTPException(400, str(e)) from None
        return {"as_of": out.as_of, "data_day": out.data_day, "state": out.state, "steps": out.steps,
                "seconds": out.seconds, "alerts": fired}

    @router.post("/watchdog")
    def watchdog():
        from quantlab.jobs.watchdog import check  # lazy: loads pandas
        with alerts.capture() as fired:
            problems = check(deps())
        return {"problems": problems, "alerts": fired}

    @router.post("/rollback")
    def rollback(version: str):
        from quantlab.jobs.rollback import rollback as roll_back  # lazy: loads pandas
        problem = roll_back(settings, version)
        if problem:
            print(problem, file=sys.stderr)
            raise HTTPException(409, "Not rolled back: the pipeline is running, or the version does not exist (see the service log)")
        return {"version": version}

    return router
