"""GET /api/overview：数据和两个产品今天的状态、最近 45 天的格子图、没处理的告警。

"今天该评哪一天"用 calendar.grading_day（和每日流水线一样）；某个产品的 state 和 /v1/status 的算法相同：
published / not_started / failed:<种类> / running / closed / conflict / duplicate / no_primary。
"""
from datetime import timedelta

from fastapi import APIRouter

from quantlab.core import runs
from quantlab.data import calendar
from quantlab.data.update import updated_through
from quantlab.sweetvaluelab import products as registry
from quantlab.sweetvaluelab import store as grade_store

PRODUCTS = registry.keys()                     # 策略的登记表（quantlab/sweetvaluelab/products.py）
BOARD_PRODUCTS = ("data", "features", *PRODUCTS)
BOARD_DAYS = 45


def state_of(conn, grades, product, day):
    """一个产品在 day 这一天当前版本的状态（/v1/status 的算法）。返回 (当前版本或 None, state, 那次运行)。"""
    primary = grades.primary_on(conn, product, day)
    if primary is None:
        return None, "no_primary", None
    version = primary["model_version"]
    done = runs.published(conn, product, day, version)
    if done:
        return version, "published", done
    run = runs.last_run(conn, product, day, version)
    if run is None:
        return version, "not_started", None
    if run["status"] == "failed":
        return version, f"failed:{run['error_kind']}", run
    return version, run["status"], run


def last_published(conn, product):
    row = runs.latest_published(conn, product, "primary")
    return None if row is None else {"as_of": row["as_of"], "model_version": row["model_version"],
                                     "published_at": row["published_at"], "seq": row["published_seq"]}


def latest_checks(conn):
    """最近一次检查的日子和结果；表里没有就是 (None, [])。"""
    day = conn.execute("select max(day) as d from data_checks").fetchone()["d"]
    if day is None:
        return None, []
    rows = conn.execute("select distinct on (name) name, level, ok, detail, checked_at, data_version from data_checks "
                        "where day = %s order by name, checked_at desc", (day,)).fetchall()
    return day, rows


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/overview")
    def overview():
        now = p.now()
        today = now.date()
        as_of = calendar.grading_day(now)
        store = p.open_store()
        data = {"updated_through": None, "version": None, "checks": {"day": None, "block_failed": 0, "warn_failed": 0}}
        if store is not None:
            data["version"] = store.version
            data["updated_through"] = updated_through(store)
        alerts = []
        with connect() as conn:
            day, checks = latest_checks(conn)
            failed = [c for c in checks if not c["ok"]]
            data["checks"] = {"day": day, "block_failed": sum(c["level"] == "block" for c in failed),
                              "warn_failed": sum(c["level"] == "warn" for c in failed)}
            alerts += [{"level": "block", "kind": "data_check", "text": f"Blocking check failed: {c['name']}: {c['detail']}",
                        "link": "/data/checks"} for c in failed if c["level"] == "block"]
            products = []
            for product in PRODUCTS:
                primary, state, run = state_of(conn, grade_store, product, as_of)
                products.append({"product": product, "as_of": as_of, "primary": primary, "state": state,
                                 "published_at": run["published_at"] if run and state == "published" else None,
                                 "last_published": last_published(conn, product)})
                if state.startswith("failed") or state == "conflict":
                    alerts.append({"level": "block" if state == "conflict" else "warn", "kind": "grades",
                                   "text": f"{product} {as_of} current version {primary}: {state}",
                                   "link": f"/s/{product}/runs?model={primary}&from={as_of}&to={as_of}"})
            board = []
            for product in BOARD_PRODUCTS:
                board += [{"product": product, **r} for r in runs.board(conn, product, today - timedelta(days=BOARD_DAYS))]
            for r in board:
                if r["status"] == "conflict":
                    alerts.append({"level": "block", "kind": "conflict",
                                   "link": f"/s/{r['product']}/runs?model={r['model_version']}&from={r['as_of']}&to={r['as_of']}",
                                   "text": f"{r['as_of']} {r['model_version']}: the rerun differs from what was published"})
            latest_data = max((r for r in board if r["product"] == "data"), key=lambda r: r["as_of"], default=None)
            if latest_data and latest_data["status"] == "failed":
                alerts.append({"level": "warn", "kind": "data", "link": "/daily?product=data",
                               "text": f"The latest data update ({latest_data['as_of']}) failed: {latest_data['error_kind']}"})
            issues = conn.execute("select count(*) as n from data_issues where status = 'open'").fetchone()["n"]
            if issues:
                alerts.append({"level": "warn", "kind": "issues", "link": "/data/review?view=issues",
                               "text": f"{issues} open data issue(s)"})
        for r in board:
            r.pop("error", None)
        return {"as_of": as_of, "now": now, "data": data, "products": products, "board": board,
                "alerts": sorted(alerts, key=lambda a: a["level"] != "block")}

    @router.get("/products")
    def products():
        """策略的列表（登记表），后台的导航和策略页读它。"""
        return {"products": registry.describe()}

    return router
