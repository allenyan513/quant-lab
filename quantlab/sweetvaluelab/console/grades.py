"""评级：某天某个版本的全部评级、两个版本的对比、一只股票的历史。查询都是 products.grades.store 里现成的。

    GET /api/grades/days?product=&model=
    GET /api/grades/{as_of}/{model}?grade=&q=&limit=   每行另带 name、sector、market_cap（评级日当时的值）
    GET /api/grades/compare?a=&b=&date=&from=&to=      另带 summary：那一天的重合度、同档、差一档以内、名次相关（compare.compare，和 ql grades compare 同一份口径）
    GET /api/tickers/{ticker}?model=&from=&to=          另带 company：最近一个评级日当时的 {name, sector, market_cap}

一天的评级（约 2,700 行）一次给完，不分页，前端自己筛选和排序。
"""
from collections import OrderedDict
from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from quantlab.api.internal.common import GRADES, save_if_allowed
from quantlab.core import runs
from quantlab.sweetvaluelab import companies as company_info
from quantlab.sweetvaluelab import compare as grade_compare
from quantlab.sweetvaluelab import store as g

HEAD = ("as_of", "model_version", "role", "data_through", "universe_name", "universe_size", "counts",
        "schema_version", "payload_hash", "published_seq", "published_at", "code_version", "data_version")


def build(connect, settings, p):
    router = APIRouter()
    agreed: dict[tuple, dict] = {}       # (a, b) → {"done": 算过的日子, "rows": {日子: 那天的一致程度}}
    company_cache: OrderedDict = OrderedDict()           # 评级日 → companies 的结果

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
            raise HTTPException(400, "grade must be one of S A B C D, or - for ungraded")
        with connect() as conn:
            run = runs.published(conn, product, as_of, model)
            if run is None:
                raise HTTPException(404, f"{model} has no published grades on {as_of}")
            rows = g.day_rows(conn, as_of, model, grade or None, limit)
            days = g.published_days(conn, model, 400)
        if q:
            rows = [r for r in rows if r["ticker"].startswith(q.strip().upper())]
        head = {k: run[k] for k in HEAD}
        head["run_id"] = str(run["run_id"])
        info = companies(p, connect, as_of, company_cache)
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
        company = companies(p, connect, latest, company_cache).get(t) if latest else None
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


def companies(p, connect, as_of: date, cache: OrderedDict) -> dict[str, dict]:
    """代码 → {name, sector, market_cap}：评级日 as_of 当时的值（products.grades.companies）。
    先读库里每日流水线存好的（company_snapshots）；没有（以前的日子）才现算一次、存回去。
    现算要读市值表，冷的实例会先下载它的全部年份，所以只在没有存的时候算。cache：这个 app 的，留最近的 8 天。"""
    if as_of in cache:
        cache.move_to_end(as_of)
        return cache[as_of]
    with connect() as conn:
        out = company_info.load(conn, as_of)
    if out is None:
        store = p.open_store()
        if store is None:
            return {}                                      # 数据目录不在：这三列显示"—"
        out = company_info.compute(store, as_of)
        save_if_allowed(connect, lambda conn: company_info.save(conn, as_of, out))
    cache[as_of] = out
    while len(cache) > 8:
        cache.popitem(last=False)
    return out


def _default_other(conn, g, product, models, a):
    """对比页没指定 B 时和谁比：A 不是当前版本就和当前版本比；A 是当前版本就和上一个当前版本（刚换下来的）比；
    再往后按版本从新到旧。**一天都没发布过的不选**（刚登记、还没跑过）：和它比是一张空页。都没发布过才退回原来的顺序。"""
    current = g.open_assignment(conn, product, role="primary")
    ended = sorted((x for x in g.assignments(conn) if x["product"] == product and x["role"] == "primary"
                    and x["effective_to"] is not None), key=lambda x: x["effective_to"], reverse=True)
    order = ([current["model_version"]] if current else []) + [x["model_version"] for x in ended] + list(reversed(models))
    order = [m for m in dict.fromkeys(order) if m != a]
    if a and g.published_days(conn, a, 1):
        mine = set(g.published_days(conn, a, 100_000))
        both = [m for m in order if mine & set(g.published_days(conn, m, 100_000))]      # 和 A 有同一天的才比得了
        if both:
            return both[0]
    return order[0] if order else None


def _default_model(conn, g, product, models):
    """页面默认看哪个版本：当前版本。它一天都还没发布过（刚换了版本，第一次还没跑）就看最近发布过评级的那个，
    免得打开是一张空页；都没发布过才退回当前版本。"""
    primary = g.open_assignment(conn, product, role="primary")
    first = primary["model_version"] if primary else None
    if first and g.published_days(conn, first, 1):
        return first
    latest = [(days[0], m) for m in models if (days := g.published_days(conn, m, 1))]
    if latest:
        return max(latest)[1]
    return first or (models[0] if models else None)
