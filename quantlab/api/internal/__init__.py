"""M6 的内部接口 /api/* 和新界面 /console（契约 K15）。

M4 的 create_app 发现这个包存在、而且 QUANTLAB_CONSOLE 不是 legacy，就调 mount，不再挂旧控制台。

    /api/login、/api/logout、/api/me     登录（auth.py）
    /api/...                             要登录；写操作要请求头 X-QuantLab: 1
    /console/...                         前端的构建产物（static/，由 M5 的镜像构建复制进来）；单页应用，
                                         找不到的路径都返回 index.html

接口清单见 docs/milestones/M6-web.md 第 3.3 节。别的里程碑的函数都经过 providers.py。
"""
from pathlib import Path

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from . import auth, backtests, data, grades, models, overview, research, runs
from .providers import Providers, Rejected, Unavailable, real_providers

STATIC = Path(__file__).parent / "static"
MODULES = (overview, grades, models, runs, backtests, data, research)

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>quant-lab</title>
<p style="font:14px system-ui;margin:40px">前端还没有构建：<code>cd web &amp;&amp; pnpm install &amp;&amp; pnpm build</code>
（产物会写到 quantlab/api/internal/static/）。本地开发也可以直接开 <code>pnpm dev</code> 的 5173 端口。</p>"""


def mount(app, settings, connect, providers: Providers | None = None, static: Path = STATIC) -> None:
    p = providers or real_providers(settings, connect)
    guard = auth.require_session(settings)
    app.include_router(auth.build(settings), prefix="/api")
    for module in MODULES:
        app.include_router(module.build(connect, settings, p), prefix="/api", dependencies=[Depends(guard)])

    @app.exception_handler(Unavailable)
    def unavailable(request, exc):
        return JSONResponse({"detail": str(exc), "unavailable": True}, status_code=503)

    @app.exception_handler(Rejected)
    def rejected(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/api/{rest:path}", include_in_schema=False)
    def no_such_api(rest: str):
        raise HTTPException(404, f"没有这个接口：/api/{rest}")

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
                raise HTTPException(404, "没有这个文件")
        if not index.is_file():
            return HTMLResponse(NOT_BUILT)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
