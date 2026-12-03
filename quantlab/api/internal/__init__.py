"""Internal API /api/* and the web pages: the public site (/, /login, /signup...) and the dashboard (/dashboard/...).

create_app calls mount to attach it.

    /api/lab/me, /api/lab/users          who am I (a new account joins here), the users admin (quantlab/api/identity.py)
    /api/...                             must pass identity.guard: the master token, or a JWT from QuantLab's Neon Auth with a verified email;
                                         endpoints that change data need the write permission
    /, PAGES, /dashboard/..., /docs/...  the frontend build output (static/, written by a local pnpm build); one single-page app.
                                         Unknown paths under /dashboard return index.html; files that exist (assets/, favicon) are served as is
    /console/...                         the old address of the dashboard: redirects to /dashboard/...

The endpoint list is the description at the top of each module in MODULES below.
"""
from pathlib import Path

import psycopg
from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from .. import identity as identity_mod
from . import backtests, data, overview, paper, pipeline, research, runs, team
from .providers import Providers, Unavailable, real_providers

STATIC = Path(__file__).parent / "static"
MODULES = (overview, runs, pipeline, backtests, data, research, team, paper)
# the public site's pages (web/src/site/): served index.html like the dashboard
PAGES = ("login", "signup", "forgot-password", "reset-password")

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>QuantLab</title>
<p style="font:14px system-ui;margin:40px">The frontend is not built yet: <code>cd web &amp;&amp; pnpm install &amp;&amp; pnpm build</code>
(output goes to quantlab/api/internal/static/). For local development you can also open <code>pnpm dev</code> on port 5173.</p>"""


def mount(app, settings, connect, providers: Providers | None = None, static: Path = STATIC,
          verifier: identity_mod.NeonVerifier | None = None) -> None:
    """verifier: tests pass their own JWT verifier (no connection to Neon)."""
    p = providers or real_providers(settings, connect)
    who = identity_mod.Identity(settings, connect, verifier)
    app.include_router(identity_mod.router(who))                # /me is not behind guard (someone not yet in the lab must be able to ask); /users guards itself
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

    @app.get("/api/{rest:path}", include_in_schema=False)
    def no_such_api(rest: str):
        raise HTTPException(404, f"No such endpoint: /api/{rest}")

    root = static.resolve()

    def index():
        f = root / "index.html"
        return FileResponse(f, headers={"Cache-Control": "no-cache"}) if f.is_file() else HTMLResponse(NOT_BUILT)

    def page(path: str = ""):
        return index()

    app.get("/", include_in_schema=False)(page)
    for name in PAGES:
        app.get(f"/{name}", include_in_schema=False)(page)

    @app.get("/dashboard", include_in_schema=False)
    @app.get("/dashboard/{path:path}", include_in_schema=False)
    @app.get("/docs", include_in_schema=False)
    @app.get("/docs/{path:path}", include_in_schema=False)
    def dashboard(path: str = ""):
        return index()

    @app.get("/console", include_in_schema=False)
    @app.get("/console/{path:path}", include_in_schema=False)
    def moved(request: Request, path: str = ""):
        q = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(f"/dashboard/{path}{q}", status_code=301)

    @app.api_route("/{name:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def static_file(request: Request, name: str):
        """A built file (assets/..., favicon.svg). A missing hashed file is a real 404, not index.html.
        Every method lands here, so an unknown path is a 404 whatever the method (not a 405 from this route)."""
        f = (root / name).resolve()
        if request.method in ("GET", "HEAD") and f.is_relative_to(root) and f.is_file():
            return FileResponse(f)
        raise HTTPException(404, "No such file")
