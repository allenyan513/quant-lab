"""The FastAPI application: /api/* routes plus the built web/ pages.

    app = create_app()                       # the store in data/qf/, web/dist/ if built
    app = create_app(data=Data(store))       # tests: any store (runs_root: any runs/ folder)

One Data is shared by every request and by the backtests the pages start
(loaded on first use, kept in memory, like a backtest's); restart `qf web`
after `qf data update`."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from qf import paths
from qf.api import backtests, companies, jobs, runs, status, strategies
from qf.backtest import RUNS
from qf.data.context import Data

WEB_DIST = paths.ROOT / "web" / "dist"


def create_app(data: Data | None = None, web_dist: Path | None = WEB_DIST, runs_root: Path = RUNS) -> FastAPI:
    app = FastAPI(title="qf", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.data = data if data is not None else Data(engine=True)
    app.state.runs = Path(runs_root)
    app.state.jobs = jobs.Jobs()
    # What a backtest started here would run with; it refuses if either changed.
    app.state.code_stamp = backtests.code_stamp()
    app.state.store_version = app.state.data.store.version()

    for r in (status, strategies, runs, backtests, jobs, companies):
        app.include_router(r.router, prefix="/api")

    if web_dist is not None and (web_dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="assets")
        if (web_dist / "fonts").exists():
            app.mount("/fonts", StaticFiles(directory=web_dist / "fonts"), name="fonts")

        @app.get("/{path:path}", include_in_schema=False)
        def page(path: str):
            # Client-side routes: every path that is not an api or asset is the app.
            if path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            return FileResponse(web_dist / "index.html")
    return app
