"""/console 的页面：总览、运行记录、某一天的评级、两个模型的对比、一只股票的历史。只读。

从 legends/qc-lab/qclab/console/routes.py 原样搬来。和旧版的差别：
- 按产品查（长期评级 grades）；
- 总览上"该评哪一天"用 K5 的 grading_day（新的每日流水线按它评级；旧的是"今天之后的下一个交易日"，那是 QC 时期提前一天评的做法）；
- 模板里显示 QC 回测号的地方，新的运行显示代码版本和数据版本（旧记录照旧显示回测号）。
"""
import hmac
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from quantlab.core import NY, runs
from quantlab.data import calendar
from quantlab.products.grades import TEST_SUFFIX, admin, store

COOKIE = "qclab_console"        # 旧控制台的 cookie 名：沿用，Allen 浏览器里已有的登录状态切换后照样有效
GRADES = ("S", "A", "B", "C", "D")
BOARD_DAYS = 45                 # 总览上显示最近多少个日历日的运行

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def _ny(value, fmt="%m-%d %H:%M"):
    return "" if value is None else value.astimezone(NY).strftime(fmt)


def _minutes(run):
    if run["started_at"] is None or run["finished_at"] is None:
        return None
    return round((run["finished_at"] - run["started_at"]).total_seconds() / 60, 1)


templates.env.filters["ny"] = _ny
templates.env.globals["minutes"] = _minutes


def _today():
    """纽约的今天。单拿出来是为了测试能把它定住（总览只显示最近 BOARD_DAYS 天）。"""
    return datetime.now(NY).date()


def cookie_value(token):
    """cookie 里放的东西：从令牌推出来的，令牌本身从不落在浏览器里。"""
    return hmac.new(token.encode(), b"qclab-console", "sha256").hexdigest()


def _state(run):
    """总览格子里一次运行的一个词，和它的颜色类。"""
    if run["published"]:
        return "published", "ok"
    if run["status"] == "failed":
        return f"failed:{run['error_kind']}", "bad"
    return run["status"], {"running": "wip", "conflict": "bad"}.get(run["status"], "muted")


def build(connect, settings, product="grades"):
    def signed_in(request: Request):
        if settings.api_token is None:          # 只有本地：没配令牌就不用登录
            return
        got = request.cookies.get(COOKIE, "")
        if not hmac.compare_digest(got.encode(), cookie_value(settings.api_token).encode()):
            raise HTTPException(303, headers={"Location": "/console/login"})

    open_router = APIRouter(prefix="/console")
    router = APIRouter(prefix="/console", dependencies=[Depends(signed_in)])

    def page(request, name, **context):
        return templates.TemplateResponse(request, name, {"page": name.removesuffix(".html"), **context})

    @open_router.get("/login", response_class=HTMLResponse)
    def login_form(request: Request):
        return page(request, "login.html", wrong=False)

    @open_router.post("/login", response_class=HTMLResponse)
    async def login(request: Request):
        token = parse_qs((await request.body()).decode()).get("token", [""])[0].strip()
        if settings.api_token is not None and not hmac.compare_digest(token.encode(), settings.api_token.encode()):
            return page(request, "login.html", wrong=True)
        out = RedirectResponse("/console", status_code=303)
        if settings.api_token is not None:
            out.set_cookie(COOKIE, cookie_value(settings.api_token), max_age=30 * 86400, path="/console",
                           httponly=True, secure=request.url.scheme == "https", samesite="lax")
        return out

    @open_router.get("/logout")
    def logout():
        out = RedirectResponse("/console/login", status_code=303)
        out.delete_cookie(COOKIE, path="/console")
        return out

    @router.get("", response_class=HTMLResponse)
    def overview(request: Request):
        today = _today()
        due = calendar.grading_day()
        with connect() as conn:
            models = admin.describe(conn, product)
            on_due = store.on_day(conn, product, due)
            board = runs.board(conn, product, today - timedelta(days=BOARD_DAYS))
            last = runs.latest_published(conn, product, "primary")
            due_runs = {r["model_version"]: r for r in board if r["as_of"] == due}
        versions = sorted({r["model_version"] for r in board} | {m["model_version"] for m in models},
                          key=lambda v: (v.endswith(TEST_SUFFIX), v))
        days = sorted({r["as_of"] for r in board}, reverse=True)
        cells = {(r["as_of"], r["model_version"]): {**r, "label": _state(r)} for r in board}
        sizes = {v: [{"x": r["as_of"].isoformat(), "y": r["universe_size"] - (r["counts"] or {}).get("ungraded", 0)}
                     for r in sorted(board, key=lambda r: r["as_of"])
                     if r["model_version"] == v and r["published"] and r["universe_size"] is not None]
                 for v in versions}
        return page(request, "overview.html", due=due, on_due=on_due, due_runs=due_runs, last=last, models=models,
                    versions=versions, days=days, cells=cells, sizes={v: s for v, s in sizes.items() if s},
                    state=_state)

    @router.get("/runs", response_class=HTMLResponse)
    def run_list(request: Request, model_version: str | None = None, status: str | None = None,
                 before: datetime | None = None, limit: Annotated[int, Query(ge=1, le=500)] = 100):
        with connect() as conn:
            rows = runs.search(conn, product, None, None, model_version or None, status or None, limit, before)
            models = store.models(conn, product)
        return page(request, "runs.html", runs=rows, model_version=model_version or "", status=status or "",
                    models=models, next_before=rows[-1]["started_at"].isoformat() if len(rows) == limit else None)

    @router.get("/day/{as_of}/{model_version}", response_class=HTMLResponse)
    def day(request: Request, as_of: date, model_version: str, grade: str | None = None):
        if grade not in (None, "", "-", *GRADES):
            raise HTTPException(400, "grade: one of S A B C D or -")
        with connect() as conn:
            run = runs.published(conn, product, as_of, model_version)
            if run is None:
                raise HTTPException(404, f"{model_version} has nothing published for {as_of}")
            rows = store.day_rows(conn, as_of, model_version, grade or None)
            days = store.published_days(conn, model_version)
        return page(request, "day.html", run=run, rows=rows, grade=grade or "", days=days, grades=GRADES)

    @router.get("/compare", response_class=HTMLResponse)
    def compare(request: Request, a: str | None = None, b: str | None = None, as_of: date | None = None):
        with connect() as conn:
            models = [m["model_version"] for m in store.models(conn, product)]
            primary = store.open_assignment(conn, product, role="primary")
            a = a or (primary["model_version"] if primary else (models[0] if models else ""))
            b = b or next((m for m in models if m != a), "")
            series = store.agreement(conn, a, b) if a and b and a != b else []
            as_of = as_of or (series[-1]["as_of"] if series else None)
            cross = store.crosstab(conn, as_of, a, b) if as_of and series else []
        table = {(r["grade_a"], r["grade_b"]): r["n"] for r in cross}
        chart = [{**s, "as_of": s["as_of"].isoformat()} for s in series]
        return page(request, "compare.html", models=models, a=a, b=b, as_of=as_of, series=series, chart=chart, table=table,
                    keys=(*GRADES, None), total=sum(table.values()),
                    same=sum(n for (ga, gb), n in table.items() if ga == gb and ga is not None))

    @router.get("/ticker", response_class=HTMLResponse)
    def ticker(request: Request, t: str = ""):
        t = t.strip().upper()
        rows = []
        if t:
            with connect() as conn:
                rows = store.ticker_history(conn, t, limit=5000, product=product)
        versions = sorted({r["model_version"] for r in rows})
        series = {v: [{"x": r["as_of"].isoformat(), "y": r["percentile"], "grade": r["grade"]}
                      for r in reversed(rows) if r["model_version"] == v and r["grade"]] for v in versions}
        return page(request, "ticker.html", t=t, rows=rows, series=series)

    outer = APIRouter()
    outer.include_router(open_router)
    outer.include_router(router)
    return outer
