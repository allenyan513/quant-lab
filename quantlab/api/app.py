"""Assembly of the HTTP service api-quant-lab. Start: uvicorn quantlab.api.app:app

    GET  /v1/...          the website reads grades (v1.py)
    /api/..., /console    console API and pages (quantlab/api/internal/). The live pages are on Cloudflare; here they are only hosted locally
    GET  /                redirect to /console
    GET  /health          no token needed
    GET  /files/...       read-only data entry point (files.py): teammates' machines read the source of truth from here. Needs the read token QCLAB_READ_TOKEN (or the master token)
    POST /tasks/...       daily pipeline, deadline check (quantlab/jobs/http.py; called on a schedule by GitHub Actions)

/v1, /tasks and /api all need `Authorization: Bearer <QCLAB_API_TOKEN>` (auth.py). Database migrations run to the latest at startup.

Moved from legends/qc-lab/qclab/api.py. /tasks/grades, /tasks/datasets and the QC client were removed: those two were for the old scheduled jobs
to call. The new daily pipeline is /tasks/daily. Calls to /tasks/grades and /tasks/datasets on the new service before the two old scheduled jobs are stopped
get a 404, with no side effects.
"""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import RedirectResponse

from quantlab.core import db
from quantlab.core import settings as settings_mod
from quantlab.sweetvaluelab import products as registry
from quantlab.sweetvaluelab import v1

from .auth import require_reader, require_token


def create_app(settings=None, connect=None, migrate=True):
    """settings: core.settings.Settings (by default read from environment variables). connect: () -> context manager for a database connection
    (default is core.db.Pool bound to QCLAB_DATABASE_URL: a connection pool, so each request does not open a new database connection).
    Tests pass their own, and migrate=False."""
    settings = settings or settings_mod.load()
    pool = None if connect else db.Pool(settings.db_url())
    connect = connect or pool
    token = require_token(settings)

    @asynccontextmanager
    async def lifespan(app):
        if migrate:
            db.migrate(settings.db_url())
        yield
        if pool is not None:
            pool.close()

    app = FastAPI(title="quantlab", version="1", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    # endpoints for the website: mounted only for strategies with v1_prefix in the registry (long-term /v1, short-term /v1/short, public since 2026-11-25)
    for p in registry.PRODUCTS.values():
        if p.v1_prefix:
            app.include_router(v1.build(connect, p.key, p.v1_prefix), dependencies=[Depends(token)])

    # the daily pipeline is called here on a schedule by GitHub Actions (quantlab/jobs/http.py). Needs a token
    from quantlab.jobs import http as jobs_http
    app.include_router(jobs_http.build(settings), dependencies=[Depends(token)])

    # read-only data entry point (no database needed)
    from . import files
    app.include_router(files.build(settings), dependencies=[Depends(require_reader(settings))])

    from . import internal
    internal.mount(app, settings, connect)

    @app.get("/")
    def root():
        return RedirectResponse("/console", status_code=303)

    @app.get("/health")
    def health():
        return {"ok": True}

    return app


def __getattr__(name):
    # `uvicorn quantlab.api.app:app` builds the app on first access, so merely importing this module (tests) needs no environment variables
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
