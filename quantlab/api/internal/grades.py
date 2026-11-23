"""评级：某天某个模型的全部评级、两个模型的对比、一只股票的历史。查询都是 products.grades.store 里现成的。

    GET /api/grades/days?product=&model=
    GET /api/grades/{as_of}/{model}?grade=&q=&limit=   每行另带 name、sector、market_cap（评级日当时的值）
    GET /api/grades/compare?a=&b=&date=&from=&to=      另带 summary：那一天的重合度、同档、差一档以内、名次相关（compare.compare，和 ql grades compare 同一份口径）
    GET /api/tickers/{ticker}?model=&from=&to=          另带 company：最近一个评级日当时的 {name, sector, market_cap}

一天的评级（约 2,700 行）一次给完，不分页，前端自己筛选和排序。
"""
from collections import OrderedDict
from datetime import date
from typing import Annotated

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

from quantlab.core import runs
from quantlab.data.portal import DataPortal
from quantlab.products.grades import compare as grade_compare
from quantlab.products.grades import store as g

from .common import GRADES, plain

HEAD = ("as_of", "model_version", "role", "data_through", "universe_name", "universe_size", "counts",
        "schema_version", "payload_hash", "published_seq", "published_at", "code_version", "data_version")


def build(connect, settings, p):
    router = APIRouter()
    agreed: dict[tuple, dict] = {}       # (a, b) → {"done": 算过的日子, "rows": {日子: 那天的一致程度}}

    def agreement(conn, a, b, first, last):
        """两个模型每天的一致程度（store.agreement），按日子缓存在这个 app 里，只算没算过的日子。

        一年的自连接在 Neon 上要 1 秒多，而发布了的评级不再变（规则 4），算过的日子结果不会变。
        每次先取两边发布过的日子（走 job_runs 的索引，很快），缺哪段补哪段：平时只有新发布的那一天要算。"""
        both = sorted(set(g.published_days(conn, a, 100_000)) & set(g.published_days(conn, b, 100_000)))
        c = agreed.setdefault((a, b), {"done": set(), "rows": {}})
        missing = [d for d in both if d not in c["done"]]
        if missing:
            for r in g.agreement(conn, a, b, missing[0], missing[-1]):
                c["rows"][r["as_of"]] = r
            c["done"].update(d for d in both if missing[0] <= d <= missing[-1])
        return [c["rows"][d] for d in both
                if d in c["rows"] and (first is None or d >= first) and (last is None or d <= last)]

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
            b = b or _default_other(conn, g, product, models, a)
            series = agreement(conn, a, b, first, last) if a and b and a != b else []
            day = day or (series[-1]["as_of"] if series else None)
            cross = g.crosstab(conn, day, a, b) if day and series else []
            summary = compare_summary(conn, p, day, a, b) if day and series else None
        return {"models": models, "a": a, "b": b, "date": day, "series": series, "crosstab": cross, "summary": summary}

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
        info = companies(p, as_of)
        blank = {"name": None, "sector": None, "market_cap": None}
        rows = [{**r, **info.get(r["ticker"], blank)} for r in rows]
        return {"head": head, "rows": rows, "days": days}

    @router.get("/tickers/{ticker}")
    def ticker(ticker: str, model: str | None = None, product: str = "grades",
               first: Annotated[date | None, Query(alias="from")] = None,
               last: Annotated[date | None, Query(alias="to")] = None):
        t = ticker.strip().upper()
        with connect() as conn:
            rows = g.ticker_history(conn, t, first, last, model or None, 20000, product=product)
        latest = max((r["as_of"] for r in rows), default=None)
        company = companies(p, latest).get(t) if latest else None
        return {"ticker": t, "models": sorted({r["model_version"] for r in rows}), "rows": rows, "company": company}

    return router


def compare_summary(conn, p, day: date, a: str, b: str) -> dict | None:
    """同一天两个模型的对比数字，直接用 compare.compare 算（ql grades compare 用的同一个函数），前后端只有一份口径：
    重合度 = 两边都有的 ÷ 较小的一边；同档、差一档以内 = 两边都评上级的里面的比例；名次相关 = 两边都评上的名次的相关系数。
    对比不了（比如有一边那天没发布）时是 None（页面上这几个数显示"—"）。"""
    try:
        r = grade_compare.compare(conn, (day, a), (day, b))
    except ValueError:
        return None
    u = r["universe"]
    return {"a": u["a"], "b": u["b"], "both": u["both"], "overlap": u["overlap"], "graded": r["graded"],
            "same_grade": r["same_grade"], "within_one": r["within_one"], "rank_corr": r["rank_corr"]}


_CACHE: OrderedDict = OrderedDict()


def companies(p, as_of: date) -> dict[str, dict]:
    """代码 → {name, sector, market_cap}：评级日 as_of 开盘前（也就是数据截止那天收盘后）能看到的公司名、行业和市值。
    DataPortal(store, as_of=评级日) 正好只看到评级用的那些数据。数据目录不在就是空的（这三列显示"—"）。
    按（数据版本, 评级日）缓存最近的 8 个：一天的评级表会被反复打开。"""
    store = p.open_store()
    if store is None:
        return {}
    key = (store.version, as_of)
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    pt = DataPortal(store, as_of=as_of)
    sec = pt.securities()
    # 同一个代码可能先后属于两只证券（老的退市了、代码给了新的）：还在交易的放后面，覆盖退市的
    sec = sec[sec["symbol_pub"].notna()]
    sec = sec.assign(_dead=sec["last_date"].notna()).sort_values("_dead", ascending=False, kind="stable")
    sectors = pt.sectors(sec.index)["sector"] if store.has("sectors") else pd.Series(dtype=object)
    caps = pt.market_cap(sec.index)["market_cap"] if store.has("market_cap") else pd.Series(dtype=float)
    out = {}
    for sid, row in sec.iterrows():
        out[row["symbol_pub"]] = {"name": plain(row.get("name")), "sector": plain(sectors.get(sid)),
                                  "market_cap": plain(caps.get(sid))}
    _CACHE[key] = out
    while len(_CACHE) > 8:
        _CACHE.popitem(last=False)
    return out


def _default_other(conn, g, product, models, a):
    """对比页没指定 B 时和谁比：先找现在的影子，再找别的还有角色的模型，最后才是排在前面的（多半是停用了的老模型）。
    **一天都没发布过的不选**（刚给了角色、还没跑过）：和它比是一张空页。都没发布过才退回原来的顺序。"""
    order = []
    shadow = g.open_assignment(conn, product, role="shadow")
    if shadow:
        order.append(shadow["model_version"])
    order += [m for m in models if g.open_assignment(conn, product, model_version=m)]
    order += models
    order = [m for m in dict.fromkeys(order) if m != a]
    if a and g.published_days(conn, a, 1):
        mine = set(g.published_days(conn, a, 100_000))
        both = [m for m in order if mine & set(g.published_days(conn, m, 100_000))]      # 和 A 有同一天的才比得了
        if both:
            return both[0]
    return order[0] if order else None


def _default_model(conn, g, product, models):
    """页面默认看哪个模型：现在的主模型。它一天都还没发布过（刚换了主模型，第一次还没跑）就看最近发布过评级的那个，
    免得打开是一张空页；都没发布过才退回主模型。"""
    primary = g.open_assignment(conn, product, role="primary")
    first = primary["model_version"] if primary else None
    if first and g.published_days(conn, first, 1):
        return first
    latest = [(days[0], m) for m in models if (days := g.published_days(conn, m, 1))]
    if latest:
        return max(latest)[1]
    return first or (models[0] if models else None)
