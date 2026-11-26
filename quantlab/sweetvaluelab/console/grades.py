"""Grades: all grades of one version on one day, comparison of two versions, one stock's history. The queries are all
ready-made in the grades store module (store.py).

    GET /api/grades/days?product=&model=
    GET /api/grades/{as_of}/{model}?grade=&q=&limit=   each row also has name, sector, market_cap (values as of the
                                                       grading day)
    GET /api/grades/compare?a=&b=&date=&from=&to=      also has summary: that day's overlap, same grade, within one
                                                       grade, rank correlation (compare.compare, same definitions as
                                                       ql grades compare)
    GET /api/tickers/{ticker}?model=&from=&to=          also has company: {name, sector, market_cap} as of the latest
                                                       grading day

One day of grades (about 2,700 rows) is sent at once, not paged; the frontend filters and sorts.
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
    agreed: dict[tuple, dict] = {}       # (a, b) -> {"done": days computed, "rows": {day: that day's agreement}}
    company_cache: OrderedDict = OrderedDict()           # grading day -> companies result

    def agreement(conn, a, b, first, last):
        """Daily agreement of two models (store.agreement), cached per day in this app; only uncomputed days are computed.

        A year of self-join takes over a second on Neon, and published grades never change, so a computed day's result
        never changes. Each call first gets the days both sides published (via the job_runs index, fast) and fills in
        whatever range is missing: normally only the newly published day."""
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
    """Comparison numbers of two models on the same day, computed with compare.compare (the same function as
    ql grades compare), so frontend and backend share one definition: overlap = in both / the smaller side; same grade,
    within one grade = shares among those graded on both; rank correlation = correlation of ranks among those graded on
    both. None when no comparison is possible (e.g. one side did not publish that day; the page shows "—")."""
    try:
        r = grade_compare.compare(conn, (day, a), (day, b))
    except ValueError:
        return None
    u = r["universe"]
    return {"a": u["a"], "b": u["b"], "both": u["both"], "overlap": u["overlap"], "graded": r["graded"],
            "same_grade": r["same_grade"], "within_one": r["within_one"], "rank_corr": r["rank_corr"]}


def companies(p, connect, as_of: date, cache: OrderedDict) -> dict[str, dict]:
    """ticker -> {name, sector, market_cap}: values as of grading day as_of (companies.py).
    First reads what the daily pipeline stored in the database (company_snapshots); only if missing (older days) is it
    computed once and stored back. Computing reads the market cap table, which a cold instance first downloads for
    every year, so it is computed only when not stored. cache: this app's, keeps the latest 8 days."""
    if as_of in cache:
        cache.move_to_end(as_of)
        return cache[as_of]
    with connect() as conn:
        out = company_info.load(conn, as_of)
    if out is None:
        store = p.open_store()
        if store is None:
            return {}                                      # no data directory: these three columns show "—"
        out = company_info.compute(store, as_of)
        save_if_allowed(connect, lambda conn: company_info.save(conn, as_of, out))
    cache[as_of] = out
    while len(cache) > 8:
        cache.popitem(last=False)
    return out


def _default_other(conn, g, product, models, a):
    """What to compare with when the compare page gives no B: if A is not current, the current version; if A is
    current, the previous current version (just switched out); after that, versions newest to oldest. **Never one that
    has not published a single day** (just registered, never run): comparing with it is an empty page. Falls back to
    that order only if none have published."""
    current = g.open_assignment(conn, product, role="primary")
    ended = sorted((x for x in g.assignments(conn) if x["product"] == product and x["role"] == "primary"
                    and x["effective_to"] is not None), key=lambda x: x["effective_to"], reverse=True)
    order = ([current["model_version"]] if current else []) + [x["model_version"] for x in ended] + list(reversed(models))
    order = [m for m in dict.fromkeys(order) if m != a]
    if a and g.published_days(conn, a, 1):
        mine = set(g.published_days(conn, a, 100_000))
        both = [m for m in order if mine & set(g.published_days(conn, m, 100_000))]      # comparable only if it shares a day with A
        if both:
            return both[0]
    return order[0] if order else None


def _default_model(conn, g, product, models):
    """Which version the page shows by default: the current version. If it has not published a single day yet (just
    switched, first run not done), the one that published grades most recently, so the page doesn't open empty; falls
    back to the current version only if none have published."""
    primary = g.open_assignment(conn, product, role="primary")
    first = primary["model_version"] if primary else None
    if first and g.published_days(conn, first, 1):
        return first
    latest = [(days[0], m) for m in models if (days := g.published_days(conn, m, 1))]
    if latest:
        return max(latest)[1]
    return first or (models[0] if models else None)
