"""Assembly of the HTTP service api-quant-lab. Start: uvicorn quantlab.api.app:app

    /api/..., /, /dashboard   API and pages: public site and dashboard (quantlab/api/internal/). The live pages are on Cloudflare; here they are only hosted locally
    GET  /health          no token needed
    GET  /files/...       data entry point (files.py; PUT adds files of a registered run): teammates' machines read the source of truth from here, and readers of the
                          daily results (results/<strategy>/<date>.json) too. Needs the read token QUANTLAB_READ_TOKEN (or the master token)
    POST /tasks/...       daily pipeline, deadline check (quantlab/jobs/http.py; called on a schedule by Cloud Scheduler)

/tasks and /api need `Authorization: Bearer <QUANTLAB_API_TOKEN>` (auth.py; /api also takes a lab member's sign-in, identity.py). Database migrations are run by hand (ql admin db migrate), not at startup.

Moved from legends/qc-lab/qclab/api.py. /tasks/grades, /tasks/datasets and the QC client were removed: those two were for the old scheduled jobs
to call. The new daily pipeline is /tasks/daily. Calls to /tasks/grades and /tasks/datasets on the new service before the two old scheduled jobs are stopped
get a 404, with no side effects. /v1 (grades for an outside website) was removed on 2026-11-27 with the grading;
calls to /v1 get a 404. The platform's output is the daily result files (quantlab/live/outputs.py).
"""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from quantlab.core import db
from quantlab.core import settings as settings_mod

from .auth import require_reader, require_token


def create_app(settings=None, connect=None):
    """settings: core.settings.Settings (by default read from environment variables). connect: () -> context manager for a database connection
    (default is core.db.Pool bound to QUANTLAB_DATABASE_URL: a connection pool, so each request does not open a new database connection).
    Tests pass their own.

    The database is not migrated here (2026-11-27, like quant-trading): Allen runs `ql admin db migrate` with ~/.config/quantlab/prod.env by hand before a release that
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
    # the daily pipeline is called here on a schedule by Cloud Scheduler (quantlab/jobs/http.py). Needs a token
    from quantlab.jobs import http as jobs_http
    app.include_router(jobs_http.build(settings), dependencies=[Depends(token)])

    # the data entry point: reading the source of truth, and adding files of a registered run (the PUT checks the database)
    from . import files
    app.include_router(files.build(settings, connect=connect), dependencies=[Depends(require_reader(settings))])

    @app.get("/health")
    def health():
        return {"ok": True}

    # console API and pages (/api, /, /dashboard). Built at startup like the rest: what made that slow was the data libraries its modules imported,
    # not the routes (issue #268); tests/web/test_modules.py keeps them out
    from . import internal
    internal.mount(app, settings, connect)
    return app


def __getattr__(name):
    # `uvicorn quantlab.api.app:app` builds the app on first access, so merely importing this module (tests) needs no environment variables
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
