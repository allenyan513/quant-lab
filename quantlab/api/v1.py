"""/v1：网站读评级的接口（只读）。v1 之内字段只加不减。

从 legends/qc-lab/qclab/grades/routes.py 原样搬来，只把固定的 PRODUCT 换成参数，好给短期评级挂一份并列的
（/v1/short，2026-11-25 起对外）。**网站一行不改**：路径、参数、返回的每个字段、状态码、ETag、内容哈希都和旧服务一样。
拿不准的地方以旧代码的行为为准。

网站只靠 /v1/feed 同步：记住存过的最后一个 seq，问后面还有什么，再逐个取内容。
/v1/status 说今天当前版本（接口里叫 primary）的结果到了没有，没到是为什么。
"""
from datetime import date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response

from quantlab.core import NY, runs
from quantlab.products.grades import admin, store

ROLES = ("primary", "shadow", "test")


def _roles(text):
    roles = tuple(r.strip() for r in text.split(",") if r.strip())
    if not roles or not set(roles) <= set(ROLES):
        raise HTTPException(400, f"role: a comma list of {ROLES}")
    return roles


def _run_view(r):
    out = {k: r[k] for k in r if k not in ("payload", "payload_text")}
    out["run_id"] = str(r["run_id"])
    return out


def _payload_response(request, row):
    if row is None:
        raise HTTPException(404, "not published")
    etag = f'"{row["payload_hash"]}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(row["payload_text"], media_type="application/json",
                    headers={"ETag": etag, "X-Published-Seq": str(row["published_seq"])})


def build(connect, product: str = "grades", prefix: str = "/v1") -> APIRouter:
    """路由。connect：() -> 数据库连接的上下文管理器。product：哪个产品；prefix：挂在哪个路径下。
    报错信息（HTTPException 的 detail）保持旧服务的英文原文：网站可能按它判断，不翻译。"""
    router = APIRouter(prefix=prefix)

    @router.get("/feed")
    def feed(after: int = 0, limit: Annotated[int, Query(ge=1, le=500)] = 50, role: str = "primary,shadow"):
        with connect() as conn:
            items = runs.feed(conn, product, after, _roles(role), limit)
        return {"items": items, "next_after": items[-1]["seq"] if items else after}

    @router.get("/grades/latest")
    def latest(request: Request, role: str = "primary"):
        if role not in ROLES:
            raise HTTPException(400, f"role: one of {ROLES}")
        with connect() as conn:
            row = runs.latest_published(conn, product, role, with_payload=True)
        return _payload_response(request, row)

    @router.get("/grades/{as_of}/{model_version}")
    def grades(request: Request, as_of: date, model_version: str):
        with connect() as conn:
            row = runs.published(conn, product, as_of, model_version, with_payload=True)
        return _payload_response(request, row)

    @router.get("/models")
    def models():
        with connect() as conn:
            return {"models": admin.describe(conn, product)}

    @router.get("/runs")
    def run_list(first: Annotated[date | None, Query(alias="from")] = None,
                 last: Annotated[date | None, Query(alias="to")] = None,
                 model_version: str | None = None, status: str | None = None,
                 limit: Annotated[int, Query(ge=1, le=1000)] = 100, before: datetime | None = None):
        with connect() as conn:
            rows = runs.search(conn, product, first, last, model_version, status, limit, before)
        return {"runs": [_run_view(r) for r in rows],
                "next_before": rows[-1]["started_at"] if len(rows) == limit else None}

    @router.get("/tickers/{ticker}")
    def ticker(ticker: str, first: Annotated[date | None, Query(alias="from")] = None,
               last: Annotated[date | None, Query(alias="to")] = None,
               model_version: str | None = None, limit: Annotated[int, Query(ge=1, le=10000)] = 1000):
        with connect() as conn:
            rows = store.ticker_history(conn, ticker.upper(), first, last, model_version, limit, product=product)
        return {"ticker": ticker.upper(), "rows": rows}

    @router.get("/status")
    def status(as_of: date | None = None):
        """as_of（默认：纽约的今天，周末退到周五）该有的当前版本的结果。这个算法照旧，不换成 calendar.grading_day：
        网站的健康检查是按旧行为写的。"""
        day = as_of or datetime.now(NY).date()
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        with connect() as conn:
            primary = store.primary_on(conn, product, day)
            if primary is None:
                return {"as_of": day, "primary": None, "state": "no_primary", "last_published": _last(conn)}
            run = runs.last_run(conn, product, day, primary["model_version"])
            done = runs.published(conn, product, day, primary["model_version"])
            last = _last(conn)
        if done:
            state = "published"
        elif run is None:
            state = "not_started"
        elif run["status"] == "failed":
            state = f"failed:{run['error_kind']}"
        else:
            state = run["status"]               # running / closed / conflict / duplicate
        return {"as_of": day, "primary": primary["model_version"], "state": state,
                "run": _run_view(run) if run else None, "last_published": last}

    def _last(conn):
        row = runs.latest_published(conn, product, "primary")
        return None if row is None else {"as_of": row["as_of"], "model_version": row["model_version"],
                                         "published_at": row["published_at"], "seq": row["published_seq"]}

    return router
