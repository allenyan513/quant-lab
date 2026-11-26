"""Endpoints on the api-quant-lab service that trigger jobs (Allen 2026-11-19: no Cloud Run Job or Cloud Scheduler,
GitHub Actions calls the service on a schedule, .github/workflows/daily.yml). All need the token (the same as /v1).

    POST /tasks/daily?as_of=&product=&models=&test=&force=    run the daily pipeline once, returns when done
    POST /tasks/watchdog                                      deadline check
    POST /tasks/rollback?version=                             point the data directory back to an old version (holding the pipeline lock)

The return value is always JSON with HTTP 200 (bad arguments give 400); "alerts" in it are the alerts sent during this request. If the caller (GitHub Actions)
sees non-empty alerts, or a problem in the deadline check, it marks that run failed and GitHub sends an email.

These endpoints are synchronous: the request hangs as long as the pipeline runs (the service's request timeout must be set to 60 minutes).
Cloud Run only gives CPU while there is a request, so it cannot return first and run in the background. Not finishing is fine: the next call continues with the step that was not done.
"""
from datetime import date
from types import SimpleNamespace

from fastapi import APIRouter, HTTPException

from . import alerts


def build(settings, deps_factory=None) -> APIRouter:
    """deps_factory: () -> daily.Deps. Default steps.real_deps(settings); tests pass fakes."""
    router = APIRouter(prefix="/tasks")

    def deps():
        if deps_factory is not None:
            return deps_factory()
        from .steps import real_deps
        return real_deps(settings)

    @router.post("/daily")
    def daily(as_of: date | None = None, product: str = "grades", models: str | None = None,
              test: bool = False, force: bool = False):
        from .daily import run
        with alerts.capture() as fired:
            try:
                out = run(deps(), as_of=as_of, products=_split(product) or ["grades"], models=_split(models),
                          test=test, force=force)
            except ValueError as e:                     # e.g. as_of is not a trading day
                raise HTTPException(400, str(e)) from None
        return {"as_of": out.as_of, "data_day": out.data_day, "state": out.state, "steps": out.steps,
                "seconds": out.seconds, "alerts": fired}

    @router.post("/watchdog")
    def watchdog():
        from quantlab.sweetvaluelab.watchdog import check
        with alerts.capture() as fired:
            problems = check(deps())
        return {"problems": problems, "alerts": fired}

    @router.post("/rollback")
    def rollback(version: str):
        from .cli import run_rollback
        d = deps()
        code = run_rollback(SimpleNamespace(version=version), settings, connect=d.connect)
        if code != 0:
            raise HTTPException(409, "Not rolled back: the pipeline is running, or the version does not exist (see the service log)")
        return {"version": version}

    return router


def _split(text):
    return [x.strip() for x in text.split(",") if x.strip()] if text else None
