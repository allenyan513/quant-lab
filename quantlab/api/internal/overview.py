"""GET /api/overview: the dashboard's home page in one request (2026-12-01, canvas https://claude.ai/artifact/H1cfLnUXJ6RBx8cjeUr2gV,
Option A): what needs you, how every strategy stands, how fresh the data is.

    as_of        the grading day (calendar.grading_day, the same as the daily pipeline)
    needs_you    [{level: block|warn|info, kind, label, text, link}], blocking first: a failed or waiting data update, failed blocking
                 checks, a strategy whose result failed today or whose config.json is refused, warning checks, quarantined stocks,
                 open data issues. Empty = nothing to do.
    strategies   one per folder in strategies/ (registry.all_strategies), by name:
                 {name, outputs: {enabled, state: written|failed|running|waiting|off, at, error_kind},
                  latest_backtest: {run_id, status, started_at, by, net, sharpe} | null, backtests, config_error}
    data         {version, updated_through, behind (trading days the data lags the grading day; 0 = up to date),
                  update: the latest data update run {as_of, status, error_kind, attempt, finished_at} | null,
                  checks: {day, total, passed, warned, blocked}, coverage: {day, priced, previous} | null (from prices.coverage),
                  quarantined (from the manifest), issues: {open, by_kind}}

Speed (the old page took 3-9 s on a cold instance): four queries on one connection, the manifest, the strategy folders, and each
outputs strategy's results/<id>/index.json kept in memory for results.INDEX_TTL seconds (results.index_cached) instead of a bucket
download per request. No table reads, no result files, no 45-day board (that lives on Daily runs).
"""
import re
from datetime import date

from fastapi import APIRouter

from quantlab.data import calendar
from quantlab.data.store import updated_through
from quantlab.engine import registry

from . import results as res

COVERAGE = re.compile(r"([\d,]+) securities with prices, ([\d,]+) on the previous")
# warning checks that are a review queue: the needs-you row links to the queue instead of the checks page
REVIEW_LINK = {"caps.suspects": "/data/review?kind=cap", "prices.suspects": "/data/review?kind=price"}


def latest_checks(conn):
    """The day and result of the latest check; (None, []) if the table has none."""
    rows = conn.execute("select distinct on (name) name, level, ok, detail, checked_at, data_version, day from data_checks "
                        "where day = (select max(day) from data_checks) order by name, checked_at desc").fetchall()
    if not rows:
        return None, []
    day = rows[0]["day"]
    return day, [{k: v for k, v in r.items() if k != "day"} for r in rows]      # rows keep the shape /api/data/checks has always had


def _coverage(checks, day) -> dict | None:
    """Stocks priced on the checked day and the day before, read from the prices.coverage check's detail."""
    c = next((c for c in checks if c["name"] == "prices.coverage"), None)
    m = COVERAGE.search(c["detail"]) if c else None
    return None if not m else {"day": day, "priced": int(m.group(1).replace(",", "")),
                               "previous": int(m.group(2).replace(",", ""))}


def _behind(through: date | None, as_of: date) -> int | None:
    """Trading days the data lags: it should reach the session before the grading day."""
    if through is None:
        return None
    want = calendar.prev_session(as_of)
    return 0 if through >= want else len(calendar.sessions_between(through, want)) - 1


def _outputs(enabled: bool, written: bool, run: dict | None) -> dict:
    """Today's result file of one strategy: written (index.json lists the grading day), failed / running (the pipeline's run
    record for that day), waiting (not yet: before the run, or the data is not in), off (outputs not enabled)."""
    if not enabled:
        return {"enabled": False, "state": "off", "at": None, "error_kind": None}
    if written:
        at = run["finished_at"] if run and run["status"] == "succeeded" else None
        return {"enabled": True, "state": "written", "at": at, "error_kind": None}
    if run and run["status"] == "failed":
        return {"enabled": True, "state": "failed", "at": run["finished_at"], "error_kind": run["error_kind"]}
    if run and run["status"] in ("running", "queued"):
        return {"enabled": True, "state": "running", "at": run["started_at"], "error_kind": None}
    return {"enabled": True, "state": "waiting", "at": None, "error_kind": None}


def _needs_you(data: dict, checks: list, strategies: list, as_of: date) -> list[dict]:
    out = []
    u = data["update"]
    if u and u["status"] == "failed":
        waiting = u["error_kind"] == "data_not_ready"
        out.append({"level": "warn" if waiting else "block", "kind": "data_update", "label": "Waiting" if waiting else "Failed",
                    "text": (f"The data update for {u['as_of']} is waiting for FMP (attempt {u['attempt']}). It retries every 30 minutes "
                             "by itself; act only if it is still missing at the 21:30 ET deadline check.") if waiting else
                            f"The data update for {u['as_of']} failed ({u['error_kind']}, attempt {u['attempt']}).",
                    "link": "/daily"})
    for c in checks:
        if not c["ok"] and c["level"] == "block":
            out.append({"level": "block", "kind": "check", "label": "Blocked", "text": f"{c['name']}: {c['detail']}",
                        "link": "/data/checks"})
    for s in strategies:
        o = s["outputs"]
        if o["state"] == "failed":
            out.append({"level": "block", "kind": "results", "label": "Failed",
                        "text": f"{s['name']}: the result file for {as_of} was not written ({o['error_kind']}).",
                        "link": f"/strategy/{s['name']}/outputs"})
        if s["config_error"]:
            out.append({"level": "warn", "kind": "config", "label": "Strategy", "text": s["config_error"],
                        "link": f"/strategy/{s['name']}"})
    for c in checks:
        if not c["ok"] and c["level"] == "warn":
            out.append({"level": "warn", "kind": "check", "label": "To judge" if c["name"] in REVIEW_LINK else "Warning",
                        "text": f"{c['name']}: {c['detail']}", "link": REVIEW_LINK.get(c["name"], "/data/checks")})
    if data["quarantined"]:
        out.append({"level": "warn", "kind": "quarantine", "label": "Quarantined",
                    "text": f"{data['quarantined']} stock(s) left out of every read until their data adds up or you judge them.",
                    "link": "/data/review?kind=split&view=queue"})
    issues = data["issues"]
    if issues["open"]:
        kinds = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(issues["by_kind"].items(), key=lambda kv: (-kv[1], kv[0])))
        out.append({"level": "info", "kind": "issues", "label": "Data issues", "text": f"{issues['open']} open: {kinds}.",
                    "link": "/data/review?view=issues"})
    return sorted(out, key=lambda x: ["block", "warn", "info"].index(x["level"]))


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/overview")
    def overview():
        now = p.now()
        as_of = calendar.grading_day(now)
        rows = registry.all_strategies(p.strategies_root)
        out = {s.id for s in res.with_outputs(p)}
        names = [r["name"] for r in rows]
        store = p.open_store()
        data = {"version": None, "updated_through": None, "behind": None, "quarantined": 0}
        if store is not None:
            data["version"] = store.version
            data["updated_through"] = updated_through(store)
            data["behind"] = _behind(data["updated_through"], as_of)
            data["quarantined"] = store.info("quarantine")["rows"]       # manifest only, no table read
        with connect() as conn:
            day, checks = latest_checks(conn)
            run_rows = conn.execute(
                "select distinct on (product) product, as_of, status, error_kind, attempt, started_at, finished_at from job_runs "
                "where product = 'data' or (product = any(%s) and as_of = %s) order by product, started_at desc",
                (sorted(out), as_of)).fetchall()
            backtests = conn.execute(
                "select distinct on (name) name, run_id, status, started_at, requested_by, place, "
                "summary->'statistics'->>'Total Return' as net, summary->'statistics'->>'Sharpe Ratio' as sharpe, "
                "count(*) over (partition by name) as n from experiments where kind = 'backtest' and name = any(%s) "
                "order by name, started_at desc", (names,)).fetchall()
            issue_rows = conn.execute("select kind, count(*)::int as n from data_issues where status = 'open' group by kind").fetchall()
        runs_by = {r["product"]: r for r in run_rows}
        bt = {r["name"]: r for r in backtests}
        data["update"] = ({k: runs_by["data"][k] for k in ("as_of", "status", "error_kind", "attempt", "finished_at")}
                          if "data" in runs_by else None)
        data["checks"] = {"day": day, "total": len(checks), "passed": sum(c["ok"] for c in checks),
                          "warned": sum(not c["ok"] and c["level"] == "warn" for c in checks),
                          "blocked": sum(not c["ok"] and c["level"] == "block" for c in checks)}
        data["coverage"] = _coverage(checks, day)
        by_kind = {r["kind"]: r["n"] for r in issue_rows}
        data["issues"] = {"open": sum(by_kind.values()), "by_kind": by_kind}
        strategies = []
        for r in rows:
            name = r["name"]
            index = res.index_cached(p, name) if name in out else None
            b = bt.get(name)
            strategies.append({
                "name": name,
                "outputs": _outputs(name in out, bool(index) and str(as_of) in (index.get("days") or []), runs_by.get(name)),
                "latest_backtest": None if b is None else {
                    "run_id": b["run_id"], "status": b["status"], "started_at": b["started_at"],
                    "by": b["requested_by"] or b["place"], "net": b["net"], "sharpe": b["sharpe"]},
                "backtests": int(b["n"]) if b else 0,
                "config_error": r["config_error"],
            })
        return {"as_of": as_of, "now": now, "needs_you": _needs_you(data, checks, strategies, as_of),
                "strategies": strategies, "data": data}

    return router
