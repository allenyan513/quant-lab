"""Assembly of the HTTP service api-quant-lab (the optional cloud part). Start: uvicorn quantlab.cloud.app:app

    GET  /health          no token needed
    GET  /files/...       the results entry (files.py): readers of the daily results (results/<strategy>/<date>.json) fetch them here.
                          Needs the read token QUANTLAB_READ_TOKEN (or the master token)
    POST /tasks/...       daily pipeline, deadline check (tasks.py; called on a schedule by Cloud Scheduler)

/tasks needs `Authorization: Bearer <QUANTLAB_API_TOKEN>` (auth.py). There is no database (2026-12-14): run records and checks are files beside the data.
The website and its dashboard API (/api, /dashboard, sign-in) were removed on 2026-12-07; the last commit with them is tagged web-last.

Moved from the old project. /tasks/grades, /tasks/datasets and the old research client were removed: those two were for the old scheduled jobs
to call. The new daily pipeline is /tasks/daily. Calls to /tasks/grades and /tasks/datasets on the new service before the two old scheduled jobs are stopped
get a 404, with no side effects. /v1 (grades for an outside website) was removed on 2026-11-27 with the grading;
calls to /v1 get a 404. The platform's output is the daily result files (quantlab/live/outputs.py).
"""
from fastapi import Depends, FastAPI

from quantlab.core import settings as settings_mod
from quantlab.data import mirror

from . import files, tasks
from .auth import require_reader, require_token


def create_app(settings=None):
    """settings: core.settings.Settings (by default read from environment variables)."""
    settings = settings or settings_mod.load()
    # a fresh instance starts with an empty data directory: mark it as the bucket's copy now, before any request reads a file
    # (without the mark a file only in the bucket looked missing: false deadline alerts on 2026-12-05 and 12-08)
    mirror.mark(settings)
    token = require_token(settings)

    app = FastAPI(title="quantlab", version="1", docs_url=None, redoc_url=None, openapi_url=None)
    # the daily pipeline is called here on a schedule by Cloud Scheduler (tasks.py). Needs a token
    app.include_router(tasks.build(settings), dependencies=[Depends(token)])

    # the results entry: the daily result files only
    app.include_router(files.build(settings), dependencies=[Depends(require_reader(settings))])

    @app.get("/health")
    def health():
        return {"ok": True}
    return app


def __getattr__(name):
    # `uvicorn quantlab.cloud.app:app` builds the app on first access, so merely importing this module (tests) needs no environment variables
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
