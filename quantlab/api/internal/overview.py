"""GET /api/overview: today's state of the data and of each live strategy's result file, the grid of the last 45 days, unhandled alerts.

"Which day to do today" uses calendar.grading_day (the same as the daily pipeline).

    results   one per live strategy (strategies/*/config.json with "live": true):
              {strategy, title, version, as_of, written, generated_at, insights, up}; as_of = the grading day, written = whether
              results/<strategy>/<as_of>.json exists (generated_at, insights and up are null until it does)
    board     rows of the grid: product data, features (their run records), then one row per live strategy and trading day
              (from its first result day). Every row has the same keys; state is the cell:
                data / features   succeeded / running / failed:<kind> ...
                a strategy        written / missing / failed:<kind> (failed only from the run records of the pipeline's results step)
"""
from datetime import date, timedelta

from fastapi import APIRouter

from quantlab.core import runs
from quantlab.data import calendar
from quantlab.data.store import updated_through
from quantlab.engine import registry

from . import results as res

BOARD_DAYS = 45
BOARD_KEYS = ("product", "as_of", "model_version", "role", "status", "error_kind", "attempt", "started_at",
              "finished_at", "data_through", "state")


def _state(run) -> str:
    return f"failed:{run['error_kind']}" if run["status"] == "failed" else run["status"]


def strategy_board(conn, s, index, first, as_of) -> list[dict]:
    """One row per trading day of a live strategy, from its first result (or as_of if it has none) back to first, newest first."""
    days = {date.fromisoformat(d) for d in (index or {}).get("days") or []}
    start = max(first, min(days) if days else as_of)
    tried = {}
    for r in runs.board(conn, s.id, first):             # newest attempt per (day, version); keep one per day
        tried.setdefault(r["as_of"], r)
    out = []
    for d in reversed(calendar.sessions_between(start, as_of)):
        r = tried.get(d)
        written = d in days
        state = "written" if written else ("failed:" + str(r["error_kind"]) if r and r["status"] == "failed" else "missing")
        row = {k: (r or {}).get(k) for k in BOARD_KEYS}
        row.update(product=s.id, as_of=d, model_version=(r or {}).get("model_version") or s.version, role="primary",
                   state=state)
        out.append(row)
    return out


def latest_checks(conn):
    """The day and result of the latest check; (None, []) if the table has none."""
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
        first = today - timedelta(days=BOARD_DAYS)
        store = p.open_store()
        data = {"updated_through": None, "version": None, "checks": {"day": None, "block_failed": 0, "warn_failed": 0},
                "quarantined": 0}
        if store is not None:
            data["version"] = store.version
            data["updated_through"] = updated_through(store)
            # stocks left out of every read (quantlab/data/quarantine.py): the count is in the manifest, no table read
            data["quarantined"] = store.info("quarantine")["rows"]
        alerts, results, board = [], [], []
        live = res.live(p)
        with connect() as conn:
            day, checks = latest_checks(conn)
            failed = [c for c in checks if not c["ok"]]
            data["checks"] = {"day": day, "block_failed": sum(c["level"] == "block" for c in failed),
                              "warn_failed": sum(c["level"] == "warn" for c in failed)}
            alerts += [{"level": "block", "kind": "data_check", "text": f"Blocking check failed: {c['name']}: {c['detail']}",
                        "link": "/data/checks"} for c in failed if c["level"] == "block"]
            for product in ("data", "features"):
                board += [{**{k: r.get(k) for k in BOARD_KEYS}, "product": product, "state": _state(r)}
                          for r in runs.board(conn, product, first)]
            titles = {s.id: (registry.info(s.id, p.strategies_root) or {}).get("title") for s in live}
            for s in live:
                index = res.index(p, s.id)
                rows = strategy_board(conn, s, index, first, as_of)
                board += rows
                body = res.read_day(p, s.id, as_of)
                got = res.counts(body) if body else {"generated_at": None, "insights": None, "up": None}
                results.append({"strategy": s.id, "title": titles.get(s.id) or s.id, "version": s.version,
                                "as_of": as_of, "written": body is not None, "generated_at": got["generated_at"],
                                "insights": got["insights"], "up": got["up"]})
                today_row = next((r for r in rows if r["as_of"] == as_of), None)
                if today_row and today_row["state"].startswith("failed"):
                    alerts.append({"level": "warn", "kind": "results", "link": f"/strategy/{s.id}",
                                   "text": f"{s.id} {as_of}: the result file was not written ({today_row['state']})"})
            latest_data = max((r for r in board if r["product"] == "data"), key=lambda r: r["as_of"], default=None)
            if latest_data and latest_data["status"] == "failed":
                alerts.append({"level": "warn", "kind": "data", "link": "/daily",
                               "text": f"The latest data update ({latest_data['as_of']}) failed: {latest_data['error_kind']}"})
            issues = conn.execute("select count(*) as n from data_issues where status = 'open'").fetchone()["n"]
            if issues:
                alerts.append({"level": "warn", "kind": "issues", "link": "/data/review?view=issues",
                               "text": f"{issues} open data issue(s)"})
        return {"as_of": as_of, "now": now, "data": data, "results": results, "board": board,
                "alerts": sorted(alerts, key=lambda a: a["level"] != "block")}

    return router
