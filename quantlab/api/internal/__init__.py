"""Internal API /api/* and the console UI /console.

create_app calls mount to attach it.

    /api/lab/me, /api/lab/join           who am I, join the lab with the invite code (quantlab/api/identity.py)
    /api/...                             must pass identity.guard: the master token, or a Neon Auth JWT (accounts shared with sweetvaluelab)
                                         and a lab member; endpoints that change data are admin only
    /console/...                         the frontend build output (static/, written by a local pnpm build); single-page app,
                                         paths that are not found all return index.html

The endpoint list is the description at the top of each module in MODULES below.
"""
from pathlib import Path

import psycopg
from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from quantlab.sweetvaluelab.admin import AdminError
from quantlab.sweetvaluelab.console import grades, models

from .. import identity as identity_mod
from . import backtests, data, overview, research, runs, team
from .providers import Providers, Unavailable, real_providers

STATIC = Path(__file__).parent / "static"
MODULES = (overview, grades, models, runs, backtests, data, research, team)   # grades and models belong to the grades (quantlab/sweetvaluelab/console/)

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>quant-lab</title>
<p style="font:14px system-ui;margin:40px">The frontend is not built yet: <code>cd web &amp;&amp; pnpm install &amp;&amp; pnpm build</code>
(output goes to quantlab/api/internal/static/). For local development you can also open <code>pnpm dev</code> on port 5173.</p>"""


def mount(app, settings, connect, providers: Providers | None = None, static: Path = STATIC,
          verifier: identity_mod.NeonVerifier | None = None) -> None:
    """verifier: tests pass their own JWT verifier (no connection to Neon)."""
    p = providers or real_providers(settings, connect)
    who = identity_mod.Identity(settings, connect, verifier)
    app.include_router(identity_mod.router(who))                # not behind guard: people who are not members yet must be able to call it
    guard = identity_mod.guard(who)
    for module in MODULES:
        app.include_router(module.build(connect, settings, p), prefix="/api", dependencies=[Depends(guard)])

    @app.exception_handler(Unavailable)
    def unavailable(request, exc):
        return JSONResponse({"detail": str(exc), "unavailable": True}, status_code=503)

    @app.exception_handler(psycopg.errors.InsufficientPrivilege)
    def not_allowed(request, exc):
        """The database refused the write: connected as the member account (qclab_member, which can only write research and backtest results)."""
        return JSONResponse({"detail": "This database account is not allowed to do that (the member account can only read, and write research and backtest results)"},
                            status_code=403)

    @app.exception_handler(AdminError)
    def rejected(request, exc):
        """Model management refused (a date conflicts with an existing role ...): the request itself is wrong, 400."""
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/api/{rest:path}", include_in_schema=False)
    def no_such_api(rest: str):
        raise HTTPException(404, f"No such endpoint: /api/{rest}")

    root = static.resolve()

    @app.get("/console", include_in_schema=False)
    @app.get("/console/{path:path}", include_in_schema=False)
    def console(path: str = ""):
        index = root / "index.html"
        if path:
            f = (root / path).resolve()
            if f.is_relative_to(root) and f.is_file():
                return FileResponse(f)
            if path.startswith("assets/"):            # a hashed file that does not exist: a real 404, do not return index.html
                raise HTTPException(404, "No such file")
        if not index.is_file():
            return HTMLResponse(NOT_BUILT)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
