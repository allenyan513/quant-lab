"""服务 api-quant-lab 上触发任务的接口（Allen 2026-11-19：不用 Cloud Run Job 和 Cloud Scheduler，
由 GitHub Actions 定时调服务，.github/workflows/daily.yml）。都要令牌（和 /v1 同一个）。

    POST /tasks/daily?as_of=&product=&models=&test=&force=    跑一遍每日流水线，做完才返回
    POST /tasks/watchdog                                      截止检查
    POST /tasks/probe?write=                                  在真实的桶上验证读写（quantlab/jobs/probe.py）
    POST /tasks/rollback?version=                             把数据目录指回一个旧版本（拿着流水线的锁）
    POST /tasks/features?from=&to=&only=                      回补一段日子的因子表（一次最多一年多；quantlab/jobs/features.py）

返回值都是 JSON，HTTP 200（参数不对是 400）；里面的 "alerts" 是这次请求发出的告警。调用方（GitHub Actions）
看到 alerts 不为空、或者截止检查有问题，就把那次运行标成失败，GitHub 发邮件。

这些接口是同步的：流水线跑多久请求就挂多久（服务的请求超时要设成 60 分钟）。
Cloud Run 只在有请求时给 CPU，所以不能先返回再在后台跑。跑不完也没关系：下一次调用接着做没做完的那一步。
"""
from datetime import date
from types import SimpleNamespace
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from . import alerts


def build(settings, deps_factory=None) -> APIRouter:
    """deps_factory：() -> daily.Deps。默认 steps.real_deps(settings)；测试传假的。"""
    router = APIRouter(prefix="/tasks")

    def deps():
        if deps_factory is not None:
            return deps_factory()
        from .steps import real_deps
        return real_deps(settings)

    @router.post("/daily")
    def daily(as_of: date | None = None, product: str = "grades", models: str | None = None,
              test: bool = False, force: bool = False):
        from .daily import run
        with alerts.capture() as fired:
            try:
                out = run(deps(), as_of=as_of, products=_split(product) or ["grades"], models=_split(models),
                          test=test, force=force)
            except ValueError as e:                     # 比如 as_of 不是交易日
                raise HTTPException(400, str(e)) from None
        return {"as_of": out.as_of, "data_day": out.data_day, "state": out.state, "steps": out.steps,
                "seconds": out.seconds, "alerts": fired}

    @router.post("/watchdog")
    def watchdog():
        from .watchdog import check
        with alerts.capture() as fired:
            problems = check(deps())
        return {"problems": problems, "alerts": fired}

    @router.post("/probe")
    def probe(write: bool = False, days: int = 365):
        from .probe import run
        return run(settings, write=write, days=days)

    @router.post("/features")
    def features(first: Annotated[date, Query(alias="from")], last: Annotated[date, Query(alias="to")],
                 only: str | None = None):
        from .features import backfill
        try:
            return backfill(settings, deps().connect, first, last, _split(only))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @router.post("/rollback")
    def rollback(version: str):
        from .cli import run_rollback
        d = deps()
        code = run_rollback(SimpleNamespace(version=version), settings, connect=d.connect)
        if code != 0:
            raise HTTPException(409, "流水线正在跑（锁被占着），等它跑完再回退")
        return {"version": version}

    return router


def _split(text):
    return [x.strip() for x in text.split(",") if x.strip()] if text else None
