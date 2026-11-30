"""Backtests and algorithms. The list comes from the experiments table (kind = backtest), details read the run directory runs/<run_id>/.
New backtests are made on a laptop (ql backtest <algorithm> --start ... --end ...) or in the cloud from a strategy's page (team.py, quantlab/runner/);
both are registered in the database and uploaded to the bucket when done. A cloud run's row carries requested_by and, while it runs, progress.

    GET  /api/backtests?name=&status=&limit=&before=
    GET  /api/backtests/compare?ids=a,b,c
    GET  /api/backtests/{run_id}              run.json plus the summary of evaluation.json, and the days that have views (insight_days)
    GET  /api/backtests/{run_id}/evaluation   the whole evaluation.json
    GET  /api/backtests/{run_id}/log?tail=500
    GET  /api/backtests/{run_id}/charts
    GET  /api/backtests/{run_id}/insights/{date}  the views issued that day (the engine's insights/<date>.json)
    GET  /api/backtests/{run_id}/orders?limit=&offset=&symbol=   the fills (the engine's trades.csv), newest first: {total, orders: [...]};
                                         symbol= keeps one symbol's (total counts those)
    GET  /api/strategies
    GET  /api/strategies/{name}/files/{path}  read only; only .py and .json under strategies/<name>/ are allowed
"""
import csv
import re
from collections import deque
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse

from quantlab.research import experiments as x

from .common import RUN_ID, read_json, run_dir, run_file, run_files

NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
READABLE = (".py", ".json")


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/backtests")
    def backtests(name: str | None = None, status: str | None = None,
                  limit: Annotated[int, Query(ge=1, le=500)] = 100, before: datetime | None = None):
        with connect() as conn:
            rows = x.find(conn, "backtest", name or None, status or None, limit, before)
            names = [r["name"] for r in conn.execute(
                "select distinct name from experiments where kind = 'backtest' order by 1").fetchall()]
        for r in rows:                                      # start and end dates are in run.json; with no run directory (run on a teammate's machine) use the parameters from registration
            run = read_json(run_file(p, r["run_id"], "run.json")) if RUN_ID.match(r["run_id"]) else None
            asked = r.get("params") or {}
            r["start"] = (run or {}).get("start") or asked.get("start")
            r["end"] = (run or {}).get("end") or asked.get("end")
        return {"backtests": rows, "names": names,
                "next_before": rows[-1]["started_at"] if len(rows) == limit else None}

    @router.get("/backtests/compare")
    def compare(ids: str):
        out = []
        for run_id in [i.strip() for i in ids.split(",") if i.strip()][:8]:
            f = run_files(p, run_id)
            ev = f["evaluation"] or {}
            out.append({"run_id": run_id, "run": f["run"], "summary": ev.get("summary"),
                        "monthly": [{"date": m["date"], "main": m.get("main")} for m in ev.get("monthly", [])]})
        return {"backtests": out}

    @router.get("/backtests/{run_id}")
    def one(run_id: str):
        if RUN_ID.match(run_id):
            from .team import _expire
            _expire(connect)
        f = run_files(p, run_id)
        with connect() as conn:
            row = x.get(conn, run_id)
            trials = x.trials(conn, row["name"]) if row else None
        if f["run"] is None and row is None:
            raise HTTPException(404, f"No such backtest: {run_id}")
        ev = f["evaluation"]
        d = run_dir(p, run_id)
        return {"run_id": run_id, "run": f["run"], "experiment": row, "trials": trials,
                "summary": ev.get("summary") if ev else (row or {}).get("summary"),
                "has_evaluation": ev is not None, "has_log": (d / "log.txt").is_file(),
                "insight_days": _days(d / "insights")}

    @router.get("/backtests/{run_id}/evaluation")
    def evaluation(run_id: str):
        ev = read_json(run_file(p, run_id, "evaluation.json"))
        if ev is None:
            raise HTTPException(404, "This run has no evaluation")
        return ev

    @router.get("/backtests/{run_id}/log")
    def log(run_id: str, tail: Annotated[int, Query(ge=1, le=200000)] = 500):
        path = run_dir(p, run_id) / "log.txt"
        if not path.is_file():
            raise HTTPException(404, "No log")
        with path.open(encoding="utf-8", errors="replace") as f:
            total, lines = 0, deque(maxlen=tail)
            for line in f:
                total += 1
                lines.append(line.rstrip("\n"))
        return {"total": total, "lines": list(lines)}

    @router.get("/backtests/{run_id}/charts")
    def charts(run_id: str):
        d = run_dir(p, run_id) / "charts"
        out = {}
        for path in sorted(d.glob("*.json")) if d.is_dir() else []:
            out[path.stem] = (read_json(path) or {}).get("series", {})
        return {"charts": out}

    @router.get("/backtests/{run_id}/insights/{day}")
    def insights(run_id: str, day: date):
        body = read_json(run_dir(p, run_id) / "insights" / f"{day.isoformat()}.json")
        if body is None:
            raise HTTPException(404, f"This backtest emitted no insights on {day}")
        return body

    @router.get("/backtests/{run_id}/orders")
    def orders(run_id: str, limit: Annotated[int, Query(ge=1, le=5000)] = 100, offset: Annotated[int, Query(ge=0)] = 0,
               symbol: str | None = None):
        path = run_file(p, run_id, "trades.csv")
        if not path.is_file():
            return {"total": 0, "orders": []}
        with path.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        rows.reverse()
        if symbol:
            rows = [r for r in rows if r["symbol"].upper() == symbol.strip().upper()]
        out = [{"day": r["day"], "symbol": r["symbol"], "quantity": _num(r["quantity"]), "price": _num(r["price"]),
                "fee": _num(r["fee"]), "tag": r.get("tag") or ""} for r in rows[offset:offset + limit]]
        return {"total": len(rows), "orders": out}

    @router.get("/strategies")
    def strategies():
        root = p.strategies_root
        with connect() as conn:
            latest = {r["name"]: r for r in conn.execute(
                "select distinct on (name) run_id, name, status, summary, started_at, finished_at from experiments "
                "where kind = 'backtest' order by name, started_at desc").fetchall()}
            live = {r["name"] for r in conn.execute("select distinct name from experiments where kind = 'live'").fetchall()}
            counts = {r["name"]: r["n"] for r in conn.execute(
                "select name, count(*)::int as n from experiments where kind = 'backtest' group by name").fetchall()}
        out = []
        for d in sorted(root.iterdir()) if root.is_dir() else []:
            if not (d / "main.py").is_file():
                continue
            config = read_json(d / "config.json") or {}
            out.append({"name": d.name, "files": _files(d), "description": config.get("description", ""),
                        "params": config.get("parameters", {}), "doc": _docstring(d / "main.py"),
                        "latest": latest.get(d.name), "backtests": counts.get(d.name, 0), "live": d.name in live})
        return {"strategies": out}

    @router.get("/strategies/{name}/files/{path:path}", response_class=PlainTextResponse)
    def strategy_file(name: str, path: str):
        if not NAME.match(name) or ".." in path.split("/") or ".." in path or path.startswith("/"):
            raise HTTPException(400, "Bad path")
        base = (p.strategies_root / name).resolve()
        f = (base / path).resolve()
        if not f.is_relative_to(base) or f.suffix not in READABLE:
            raise HTTPException(400, "Only .py and .json files in the strategy folder can be read")
        if not f.is_file():
            raise HTTPException(404, "No such file")
        return PlainTextResponse(f.read_text(encoding="utf-8", errors="replace"))

    return router


def _num(text: str) -> float | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _days(d) -> list[str]:
    return sorted(g.stem for g in d.glob("*.json")) if d.is_dir() else []


def _files(d):
    return sorted(str(f.relative_to(d)) for f in d.rglob("*")
                  if f.is_file() and f.suffix in READABLE and "__pycache__" not in f.parts)


def _docstring(path):
    """The first paragraph of the description of the first class in main.py (one sentence shown in the list)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'class \w+\(.*?\):\s*\n\s*"""(.*?)(?:\n\s*\n|""")', text, re.S)
    return " ".join(m.group(1).split()) if m else ""

