"""The runner service (Cloud Run service runner-quant-lab: same image as the API, command `uvicorn quantlab.runner.app:app`).

    GET  /health
    POST /run {"run_id": "..."}    needs `Authorization: Bearer <QCLAB_RUNNER_TOKEN>`; runs that queued backtest to the end and returns
                                   {"run_id", "status": "completed" | "failed" | "skipped"}

Everything about the run (strategy, dates, parameters, who asked) is read from its experiments row, not from the request.
"""
import re
import secrets

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

RUN_ID = re.compile(r"^\d{8}T\d{6}-[0-9a-f]{6}$")


class RunBody(BaseModel):
    run_id: str


def create_app(settings=None, execute=None) -> FastAPI:
    """execute: (settings, run_id) -> dict; default quantlab.runner.execute (tests pass a fake)."""
    from quantlab.core import settings as settings_mod

    from . import execute as real_execute
    settings = settings or settings_mod.load()
    run = execute or real_execute
    if not settings.runner_token:
        raise RuntimeError("QCLAB_RUNNER_TOKEN is not set: the runner refuses to start without it")
    app = FastAPI(title="quantlab runner", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/run")
    def run_one(body: RunBody, authorization: str | None = Header(None)):
        given = (authorization or "").removeprefix("Bearer ").strip()
        if not secrets.compare_digest(given.encode(), settings.runner_token.encode()):
            raise HTTPException(401, "Bad token")
        if not RUN_ID.match(body.run_id):
            raise HTTPException(400, "Malformed run_id")
        return run(settings, body.run_id)

    return app


def __getattr__(name):
    # `uvicorn quantlab.runner.app:app` builds the app on first access, so importing this module (tests) needs no environment variables
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
