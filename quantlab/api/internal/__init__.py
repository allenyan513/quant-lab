"""内部接口 /api/* 和后台界面 /console。

create_app 调 mount 把它挂上。

    /api/login、/api/logout、/api/me     登录（auth.py）
    /api/...                             要登录；写操作要请求头 X-QuantLab: 1
    /console/...                         前端的构建产物（static/，本机 pnpm build 写进来）；单页应用，
                                         找不到的路径都返回 index.html

接口清单就是下面 MODULES 里各模块开头的说明。
"""
from pathlib import Path

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from quantlab.products.grades.admin import AdminError

from . import auth, backtests, data, grades, models, overview, research, runs
from .providers import Providers, Unavailable, real_providers

STATIC = Path(__file__).parent / "static"
MODULES = (overview, grades, models, runs, backtests, data, research)

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>quant-lab</title>
<p style="font:14px system-ui;margin:40px">前端还没有构建：<code>cd web &amp;&amp; pnpm install &amp;&amp; pnpm build</code>
（产物会写到 quantlab/api/internal/static/）。本地开发也可以直接开 <code>pnpm dev</code> 的 5173 端口。</p>"""


def mount(app, settings, connect, providers: Providers | None = None, static: Path = STATIC) -> None:
    p = providers or real_providers(settings, connect)
    guard = auth.require_session(settings)

    if settings.edge_secret:
        import hmac
        want = settings.edge_secret.encode()

        @app.middleware("http")
        async def only_from_edge(request, call_next):
            """配了 QUANTLAB_EDGE_SECRET：后台（/api、/console）只认 Cloudflare 的 Worker 转发来的请求（带 x-edge-secret）。
            /v1（网站）、/tasks（定时）、/health 不受影响。"""
            path = request.url.path
            if path.startswith(("/api/", "/console")) and not hmac.compare_digest(
                    request.headers.get("x-edge-secret", "").encode(), want):
                return JSONResponse({"detail": "后台只能从 lab.sweetvaluelab.com 访问"}, status_code=403)
            return await call_next(request)
    app.include_router(auth.build(settings), prefix="/api")
    for module in MODULES:
        app.include_router(module.build(connect, settings, p), prefix="/api", dependencies=[Depends(guard)])

    @app.exception_handler(Unavailable)
    def unavailable(request, exc):
        return JSONResponse({"detail": str(exc), "unavailable": True}, status_code=503)

    @app.exception_handler(AdminError)
    def rejected(request, exc):
        """模型管理拒绝了（日期和已有的角色冲突……）：请求本身不对，400。"""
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
