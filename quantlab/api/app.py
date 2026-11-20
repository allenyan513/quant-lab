"""HTTP 服务 api-qc-lab 的装配（契约 K15）。启动：uvicorn quantlab.api.app:app

    GET  /v1/...          网站读评级（v1.py）
    GET  /console/...     Allen 的只读页面（旧控制台；有 M6 的 quantlab.api.internal 时由它接管）
    GET  /                跳到 /console
    GET  /health          不要令牌
    POST /tasks/...       每日流水线、截止检查（M5 的 quantlab/jobs/http.py；GitHub Actions 定时调）

除了 /health 和 /console，所有路径都要 `Authorization: Bearer <QCLAB_API_TOKEN>`。启动时把数据库迁移到最新。

从 legends/qc-lab/qclab/api.py 搬来。去掉了 /tasks/grades、/tasks/datasets 和 QC 客户端：那两个是给旧的定时任务
调的。新的每日流水线是 /tasks/daily（M5）。旧的两个定时任务停掉之前调到新服务的 /tasks/grades、/tasks/datasets
会得到 404，没有副作用。
"""
import importlib
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import RedirectResponse

from quantlab.core import db
from quantlab.core import settings as settings_mod

from . import v1
from .auth import require_token
from .console import routes as console_routes


def short_enabled(settings) -> bool:
    """短期评级的 /v1/short 挂不挂（B 阶段）。A 阶段不挂。"""
    return False


def _internal():
    """M6 的内部接口包；不存在就是 None。包在、但它自己缺了依赖时照常报错。"""
    try:
        return importlib.import_module("quantlab.api.internal")
    except ModuleNotFoundError as e:
        if e.name != "quantlab.api.internal":
            raise
        return None


def create_app(settings=None, connect=None, migrate=True):
    """settings：core.settings.Settings（默认从环境变量读）。connect：() -> 数据库连接的上下文管理器
    （默认是 core.db.Pool 绑上 QCLAB_DATABASE_URL：连接池，免得每个请求都新连一次数据库）。
    测试传自己的，并且 migrate=False。"""
    settings = settings or settings_mod.load()
    pool = None if connect else db.Pool(settings.db_url())
    connect = connect or pool
    token = require_token(settings)

    @asynccontextmanager
    async def lifespan(app):
        if migrate:
            db.migrate(settings.db_url())
        yield
        if pool is not None:
            pool.close()

    app = FastAPI(title="quantlab", version="1", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.include_router(v1.build(connect, "grades", "/v1"), dependencies=[Depends(token)])
    if short_enabled(settings):
        app.include_router(v1.build(connect, "grades_short", "/v1/short"), dependencies=[Depends(token)])

    # 每日流水线由 GitHub Actions 定时调这里（M5，quantlab/jobs/http.py）。要令牌
    from quantlab.jobs import http as jobs_http
    app.include_router(jobs_http.build(settings), dependencies=[Depends(token)])

    internal = _internal()
    if internal is not None and settings.console != "legacy":
        internal.mount(app, settings, connect)
    else:
        app.include_router(console_routes.build(connect, settings))

    @app.get("/")
    def root():
        return RedirectResponse("/console", status_code=303)

    @app.get("/health")
    def health():
        return {"ok": True}

    return app


def __getattr__(name):
    # `uvicorn quantlab.api.app:app` 第一次访问时才建 app，所以只是导入这个模块（测试）不需要环境变量
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
