"""HTTP 服务 api-quant-lab 的装配。启动：uvicorn quantlab.api.app:app

    GET  /v1/...          网站读评级（v1.py）
    /api/...、/console    后台的接口和页面（quantlab/api/internal/）。线上的页面在 Cloudflare，这里只在本机托管
    GET  /                跳到 /console
    GET  /health          不要令牌
    GET  /files/...       只读的数据入口（files.py）：队员的机器从这里读正本。要只读令牌 QCLAB_READ_TOKEN（或主令牌）
    POST /tasks/...       每日流水线、截止检查（quantlab/jobs/http.py；GitHub Actions 定时调）

/v1、/tasks、/api 都要 `Authorization: Bearer <QCLAB_API_TOKEN>`（auth.py）。启动时把数据库迁移到最新。

从 legends/qc-lab/qclab/api.py 搬来。去掉了 /tasks/grades、/tasks/datasets 和 QC 客户端：那两个是给旧的定时任务
调的。新的每日流水线是 /tasks/daily。旧的两个定时任务停掉之前调到新服务的 /tasks/grades、/tasks/datasets
会得到 404，没有副作用。
"""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import RedirectResponse

from quantlab.core import db
from quantlab.core import settings as settings_mod
from quantlab.sweetvaluelab import products as registry
from quantlab.sweetvaluelab import v1

from .auth import require_reader, require_token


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
    # 给网站的接口：登记表里写了 v1_prefix 的策略才挂（长期 /v1，短期 /v1/short，2026-11-25 起对外）
    for p in registry.PRODUCTS.values():
        if p.v1_prefix:
            app.include_router(v1.build(connect, p.key, p.v1_prefix), dependencies=[Depends(token)])

    # 每日流水线由 GitHub Actions 定时调这里（quantlab/jobs/http.py）。要令牌
    from quantlab.jobs import http as jobs_http
    app.include_router(jobs_http.build(settings), dependencies=[Depends(token)])

    # 只读的数据入口（不要数据库）
    from . import files
    app.include_router(files.build(settings), dependencies=[Depends(require_reader(settings))])

    from . import internal
    internal.mount(app, settings, connect)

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
