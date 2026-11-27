"""Assembly of the HTTP service api-quant-lab. Start: uvicorn quantlab.api.app:app

    /api/..., /console    console API and pages (quantlab/api/internal/). The live pages are on Cloudflare; here they are only hosted locally
    GET  /                redirect to /console
    GET  /health          no token needed
    GET  /files/...       read-only data entry point (files.py): teammates' machines read the source of truth from here, and readers of the
                          daily results (results/<strategy>/<date>.json, e.g. sweetvaluelab.com) too. Needs the read token QCLAB_READ_TOKEN (or the master token)
    POST /tasks/...       daily pipeline, deadline check (quantlab/jobs/http.py; called on a schedule by GitHub Actions)

/tasks and /api need `Authorization: Bearer <QCLAB_API_TOKEN>` (auth.py; /api also takes a lab member's sign-in, identity.py). Database migrations are run by hand (ql db migrate), not at startup.

Moved from legends/qc-lab/qclab/api.py. /tasks/grades, /tasks/datasets and the QC client were removed: those two were for the old scheduled jobs
to call. The new daily pipeline is /tasks/daily. Calls to /tasks/grades and /tasks/datasets on the new service before the two old scheduled jobs are stopped
get a 404, with no side effects. /v1 (the grades the website used to pull) was removed on 2026-11-27: the website reads the daily
result files instead (quantlab/outputs.py), and calls to /v1 get a 404.
"""
import os
import sys
import threading
import time
from contextlib import asynccontextmanager

import anyio
from fastapi import Depends, FastAPI
from fastapi.responses import RedirectResponse

from quantlab.core import db
from quantlab.core import settings as settings_mod

from .auth import require_reader, require_token


# Startup timing (2026-11-27): Cloud Run cold starts take 6-9 s before uvicorn logs "Started server process", and its logs don't say where
# the time goes. Two lines: when loading starts (below) and when the app is built (__getattr__).
def _uptime() -> float | None:
    """Seconds since this machine (the Cloud Run instance) booted; None where there is no /proc (macOS)."""
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except OSError:
        return None


def _process_started() -> float | None:
    """Uptime at which this Python process started (field 22 of /proc/self/stat, in clock ticks)."""
    try:
        with open("/proc/self/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        return int(fields[19]) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def _boot_info() -> str:
    """The /proc numbers, or why there are none."""
    up, started = _uptime(), _process_started()
    if up is None or started is None:
        return f"no /proc numbers (uptime={up}, process start={started})"
    return f"instance boot -> python started {started:.2f} s, python started -> now {up - started:.2f} s"


def _startup_log(text: str) -> None:
    print(f"Startup: {text}", file=sys.stderr, flush=True)


# Printed as soon as uvicorn imports this module: the log timestamp of this line, minus Cloud Run's "Starting new instance", is the platform's part
# (/proc numbers alone printed nothing on Cloud Run on 11-27, so this one needs no /proc)
_LOADING = time.monotonic()
_startup_log("python is loading the app")


def create_app(settings=None, connect=None):
    """settings: core.settings.Settings (by default read from environment variables). connect: () -> context manager for a database connection
    (default is core.db.Pool bound to QCLAB_DATABASE_URL: a connection pool, so each request does not open a new database connection).
    Tests pass their own.

    The database is not migrated here (2026-11-27, like quant-trading): Allen runs `ql db migrate` with .env.prod by hand before a release that
    carries a migration, so starting an instance touches no database. A migration left unrun is caught by the nightly deadline check (jobs/watchdog.py)."""
    settings = settings or settings_mod.load()
    pool = None if connect else db.Pool(settings.db_url())
    connect = connect or pool
    token = require_token(settings)

    @asynccontextmanager
    async def lifespan(app):
        yield
        if pool is not None:
            pool.close()

    app = FastAPI(title="quantlab", version="1", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    # the daily pipeline is called here on a schedule by GitHub Actions (quantlab/jobs/http.py). Needs a token
    from quantlab.jobs import http as jobs_http
    app.include_router(jobs_http.build(settings), dependencies=[Depends(token)])

    # read-only data entry point (no database needed)
    from . import files
    app.include_router(files.build(settings), dependencies=[Depends(require_reader(settings))])

    @app.get("/")
    def root():
        return RedirectResponse("/console", status_code=303)

    @app.get("/health")
    def health():
        return {"ok": True}

    # The console API and pages (/api, /console: internal/) pull in pandas, pyarrow, numpy, duckdb, exchange_calendars and jwt: 4.4 s of a cold
    # Cloud Run start on 11-27, and /health, /files and /tasks need none of them. So they are built on the first request that reaches them.
    def console():
        t = time.monotonic()
        from . import internal
        inner = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        internal.mount(inner, settings, connect)
        _startup_log(f"console API built on its first request in {time.monotonic() - t:.2f} s")
        return inner

    app.mount("/", BuiltOnFirstRequest(console))   # last: every route above is matched first
    return app


class BuiltOnFirstRequest:
    """An ASGI app made by build() when the first request reaches it. Building runs in a worker thread, so /health etc. keep answering meanwhile;
    if it raises, that request fails and the next one tries again."""

    def __init__(self, build):
        self._build, self._app, self._lock = build, None, threading.Lock()

    def _get(self):
        with self._lock:
            if self._app is None:
                self._app = self._build()
            return self._app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":     # mounted apps get no lifespan events from the parent; nothing to do anyway
            return
        inner = self._app or await anyio.to_thread.run_sync(self._get)
        await inner(scope, receive, send)


def __getattr__(name):
    # `uvicorn quantlab.api.app:app` builds the app on first access, so merely importing this module (tests) needs no environment variables
    if name == "app":
        globals()["app"] = create_app()
        _startup_log(f"app built {time.monotonic() - _LOADING:.2f} s after loading started; {_boot_info()}")
        timer = sys.modules.get("sitecustomize")   # the import timer, only on Cloud Run (sitecustomize.py)
        if hasattr(timer, "report"):
            _startup_log(timer.report())
            timer.stop()
        return globals()["app"]
    raise AttributeError(name)
