"""评级：某天某个模型的全部评级、两个模型的对比、一只股票的历史。查询都是 M4 store 里现成的（经过提供者）。

    GET /api/grades/days?product=&model=
    GET /api/grades/{as_of}/{model}?grade=&q=&limit=
    GET /api/grades/compare?a=&b=&date=&from=&to=
    GET /api/tickers/{ticker}?model=&from=&to=

一天的评级（约 2,700 行）一次给完，不分页，前端自己筛选和排序。
"""
from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from quantlab.core import runs

from .common import GRADES

HEAD = ("as_of", "model_version", "role", "data_through", "universe_name", "universe_size", "counts",
        "schema_version", "payload_hash", "published_seq", "published_at", "code_version", "data_version")


def build(connect, settings, p):
    router = APIRouter()
    g = p.grades

    @router.get("/grades/days")
    def days(product: str = "grades", model: str | None = None, limit: Annotated[int, Query(ge=1, le=2000)] = 400):
        with connect() as conn:
            models = [m["model_version"] for m in g.models(conn, product)]
            model = model or _default_model(conn, g, product, models)
            out = g.published_days(conn, model, limit) if model else []
        return {"product": product, "model": model, "models": models, "days": out}

    @router.get("/grades/compare")
    def compare(a: str | None = None, b: str | None = None, product: str = "grades",
                day: Annotated[date | None, Query(alias="date")] = None,
                first: Annotated[date | None, Query(alias="from")] = None,
                last: Annotated[date | None, Query(alias="to")] = None):
        with connect() as conn:
            models = [m["model_version"] for m in g.models(conn, product)]
            a = a or _default_model(conn, g, product, models)
            b = b or next((m for m in models if m != a), None)
            series = g.agreement(conn, a, b, first, last) if a and b and a != b else []
            day = day or (series[-1]["as_of"] if series else None)
            cross = g.crosstab(conn, day, a, b) if day and series else []
        return {"models": models, "a": a, "b": b, "date": day, "series": series, "crosstab": cross}

    @router.get("/grades/{as_of}/{model}")
    def day_grades(as_of: date, model: str, grade: str | None = None, q: str | None = None,
                   limit: Annotated[int, Query(ge=1, le=10000)] = 10000, product: str = "grades"):
        if grade not in (None, "", "-", *GRADES):
            raise HTTPException(400, "grade 只能是 S A B C D 之一，或者 - 表示没评上级的")
        with connect() as conn:
            run = runs.published(conn, product, as_of, model)
            if run is None:
                raise HTTPException(404, f"{model} 在 {as_of} 没有发布过评级")
            rows = g.day_rows(conn, as_of, model, grade or None, limit)
            days = g.published_days(conn, model, 400)
        if q:
            rows = [r for r in rows if r["ticker"].startswith(q.strip().upper())]
        head = {k: run[k] for k in HEAD}
        head["run_id"] = str(run["run_id"])
        return {"head": head, "rows": rows, "days": days}

    @router.get("/tickers/{ticker}")
    def ticker(ticker: str, model: str | None = None, product: str = "grades",
               first: Annotated[date | None, Query(alias="from")] = None,
               last: Annotated[date | None, Query(alias="to")] = None):
        t = ticker.strip().upper()
        with connect() as conn:
            rows = g.ticker_history(conn, t, first, last, model or None, 20000, product=product)
        return {"ticker": t, "models": sorted({r["model_version"] for r in rows}), "rows": rows}

    return router


def _default_model(conn, g, product, models):
    primary = g.open_assignment(conn, product, role="primary")
    if primary:
        return primary["model_version"]
    return models[0] if models else None
