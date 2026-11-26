"""内部接口 /api/* 和后台界面 /console。

create_app 调 mount 把它挂上。

    /api/lab/me、/api/lab/join           我是谁、用邀请码加入实验室（quantlab/api/identity.py）
    /api/...                             要过 identity.guard：主令牌，或者 Neon Auth 的 JWT（和 sweetvaluelab 共用的账号）
                                         而且是实验室成员；会改数据的接口只给 admin
    /console/...                         前端的构建产物（static/，本机 pnpm build 写进来）；单页应用，
                                         找不到的路径都返回 index.html

接口清单就是下面 MODULES 里各模块开头的说明。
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
MODULES = (overview, grades, models, runs, backtests, data, research, team)   # grades、models 是评级的（quantlab/sweetvaluelab/console/）

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>quant-lab</title>
<p style="font:14px system-ui;margin:40px">The frontend is not built yet: <code>cd web &amp;&amp; pnpm install &amp;&amp; pnpm build</code>
(output goes to quantlab/api/internal/static/). For local development you can also open <code>pnpm dev</code> on port 5173.</p>"""


def mount(app, settings, connect, providers: Providers | None = None, static: Path = STATIC,
          verifier: identity_mod.NeonVerifier | None = None) -> None:
    """verifier：测试里传自己的 JWT 核对器（不连 Neon）。"""
    p = providers or real_providers(settings, connect)
    who = identity_mod.Identity(settings, connect, verifier)
    app.include_router(identity_mod.router(who))                # 不过 guard：还不是成员的人也要能调
    guard = identity_mod.guard(who)
    for module in MODULES:
        app.include_router(module.build(connect, settings, p), prefix="/api", dependencies=[Depends(guard)])

    @app.exception_handler(Unavailable)
    def unavailable(request, exc):
        return JSONResponse({"detail": str(exc), "unavailable": True}, status_code=503)

    @app.exception_handler(psycopg.errors.InsufficientPrivilege)
    def not_allowed(request, exc):
        """库拒绝了写操作：连的是队员账号（qclab_member，只能写研究和回测结果）。"""
        return JSONResponse({"detail": "This database account is not allowed to do that (the member account can only read, and write research and backtest results)"},
                            status_code=403)

    @app.exception_handler(AdminError)
    def rejected(request, exc):
        """模型管理拒绝了（日期和已有的角色冲突……）：请求本身不对，400。"""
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
            if path.startswith("assets/"):            # 带哈希的文件不存在：真的 404，别返回 index.html
                raise HTTPException(404, "No such file")
        if not index.is_file():
            return HTMLResponse(NOT_BUILT)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
