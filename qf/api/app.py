"""The FastAPI application: /api/* routes plus the built web/ pages.

    app = create_app()                       # the store in data/qf/, web/dist/ if built
    app = create_app(data=Data(store))       # tests: any store (runs_root / ledger_root: any folders)

One Data is shared by every request and by the backtests the pages start
(loaded on first use, kept in memory, like a backtest's); restart `qf web`
after `qf data update`."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from qf import paths
from qf.api import backtests, companies, factors, ibkr_paper, jobs, quality, runs, shadow, status, strategies
from qf.backtest import RUNS
from qf.data.context import Data
from qf.live import daily as live_daily
from qf.live import ibkr

WEB_DIST = paths.ROOT / "web" / "dist"


def create_app(data: Data | None = None, web_dist: Path | None = WEB_DIST, runs_root: Path = RUNS,
               ledger_root: Path | None = None, ib_root: Path | None = None, ib_connect=None) -> FastAPI:
    """ib_root / ib_connect: the daily books (data/ib/) and how to reach IB
    Gateway (qf.live.ibkr.connect); tests pass a folder and a fake broker."""
    app = FastAPI(title="qf", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.data = data if data is not None else Data(engine=True)
    app.state.runs = Path(runs_root)
    app.state.ledgers = Path(ledger_root) if ledger_root is not None else paths.LEDGER
    app.state.ib_books = Path(ib_root) if ib_root is not None else live_daily.ROOT
    app.state.ib_connect = ib_connect or ibkr.connect
    app.state.jobs = jobs.Jobs()
    # What a job started here would run with; it refuses if either changed (jobs.check_unchanged).
    app.state.code_stamp = jobs.code_stamp()
    app.state.store_version = app.state.data.store.version()
    app.state.reviews_stamp = quality.reviews_stamp()

    for r in (status, strategies, runs, backtests, factors, jobs, companies, quality, shadow, ibkr_paper):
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
