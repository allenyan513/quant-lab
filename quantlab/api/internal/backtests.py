"""Backtests and algorithms. The list comes from the experiments table (kind = backtest), details read the run directory runs/<run_id>/.
New backtests are made on a laptop (ql backtest run <algorithm>, over the dates set in its code): registered in the database and the run directory uploaded
when done (through /files from a teammate's laptop, quantlab/api/files.py). The row carries requested_by (git email) and, while it runs, progress.

    GET  /api/backtests?name=&status=&limit=&before=
    GET  /api/backtests/{run_id}              run.json plus the summary of evaluation.json, and the days that have views (insight_days)
    GET  /api/backtests/{run_id}/evaluation   the whole evaluation.json
    GET  /api/backtests/{run_id}/log?tail=500
    GET  /api/backtests/{run_id}/charts
    GET  /api/backtests/{run_id}/insights/{date}  the views issued that day (the engine's insights/<date>.json)
    GET  /api/backtests/{run_id}/orders?limit=&offset=&symbol=   the fills (the engine's trades.csv), newest first: {total, orders: [...]};
                                         symbol= keeps one symbol's (total counts those)
    GET  /api/backtests/{run_id}/positions    the holdings at the last day's close (the engine's positions.json, 2026-12-02):
                                         {day, cash, equity, positions: [...]} as a paper day has them; day None for a run without it
    GET  /api/strategies/{name}/files/{path}  read only; only .py and .json under strategies/<name>/ are allowed
"""
import csv
import json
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

    @router.get("/backtests/{run_id}")
    def one(run_id: str):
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

    @router.get("/backtests/{run_id}/positions")
    def positions(run_id: str):
        path = run_file(p, run_id, "positions.json")
        if not path.is_file():                 # no orders, or a run from before 2026-12-02
            return {"day": None, "cash": None, "equity": None, "positions": []}
        return json.loads(path.read_text(encoding="utf-8"))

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
