"""内部接口 /api/* 和后台界面 /console。

create_app 调 mount 把它挂上。

    /api/...                             要令牌：Authorization: Bearer <QCLAB_API_TOKEN>（和 /v1 同一把）
    /console/...                         前端的构建产物（static/，本机 pnpm build 写进来）；单页应用，
                                         找不到的路径都返回 index.html

接口清单就是下面 MODULES 里各模块开头的说明。
"""
from pathlib import Path

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from quantlab.products.grades.admin import AdminError

from ..auth import require_token
from . import backtests, data, grades, models, overview, research, runs
from .providers import Providers, Unavailable, real_providers

STATIC = Path(__file__).parent / "static"
MODULES = (overview, grades, models, runs, backtests, data, research)

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>quant-lab</title>
<p style="font:14px system-ui;margin:40px">前端还没有构建：<code>cd web &amp;&amp; pnpm install &amp;&amp; pnpm build</code>
（产物会写到 quantlab/api/internal/static/）。本地开发也可以直接开 <code>pnpm dev</code> 的 5173 端口。</p>"""


def mount(app, settings, connect, providers: Providers | None = None, static: Path = STATIC) -> None:
    p = providers or real_providers(settings, connect)
    guard = require_token(settings)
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
