"""The FastAPI application: /api/* routes plus the built web/ pages.

    app = create_app()                       # the store in data/qf/, web/dist/ if built
    app = create_app(data=Data(store))       # tests: any store

One Data is shared by every request (loaded on first use, kept in memory,
like a backtest's); restart `qf web` after `qf data update`."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from qf import paths
from qf.api import status
from qf.data.context import Data

WEB_DIST = paths.ROOT / "web" / "dist"


def create_app(data: Data | None = None, web_dist: Path | None = WEB_DIST) -> FastAPI:
    app = FastAPI(title="qf", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.data = data if data is not None else Data()

    app.include_router(status.router, prefix="/api")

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
