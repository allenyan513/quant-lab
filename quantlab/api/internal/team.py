"""Strategies: the ones registered with ql new (quantlab/engine/registry.py) and the live ones (strategies/*/config.json with "live": true,
quantlab/outputs.py). The console's left side lists them; click one to see its backtests and, for a live one, its daily results.

    GET  /api/team/strategies            every registered strategy plus every live one that is not registered: name, display name, author,
                                         description, number of backtests, latest one; live, version (of a live strategy, from its config.json),
                                         latest_result {as_of, generated_at, insights, up} (the latest result file) or null
    GET  /api/team/strategies/{name}     one strategy (the same fields): registration info, each backtest (experiments, kind = backtest,
                                         name = strategy name), newest first, with statistics (summary.statistics: annualized return,
                                         Sharpe, max drawdown ...), has_curve (equity curve uploaded), engine_standard (the engine is the same
                                         as this server's code: online runs main, so seen online it means "same as main"; old backtests without
                                         a recorded fingerprint are null). A live strategy that is not registered works too
    GET  /api/team/strategies/{name}/curves?ids=a,b   the equity curves (backtest_curves) of these backtests, overlaid for comparison
    GET  /api/team/strategies/{name}/results          results/<name>/index.json: {strategy, version, latest, days: [...]}; 404 if none
    GET  /api/team/strategies/{name}/results/{date}   results/<name>/<date>.json exactly as written (format 1, quantlab/outputs.py); 404 if none

The strategy detail also carries `code`: {version (this server's code version: a commit, or the Cloud Run revision), files, parameters (get_parameter defaults and
config.json parameters), start (set_start_date in main.py), today (the latest end date a run may ask for), cash and
benchmark (set_cash / set_benchmark in main.py, else the engine's defaults $100,000 and SPY; cash_set says which)} for the Code tab.

Registration is by the command line ql new; the console cannot change it.
"""
import re
from datetime import date

from fastapi import APIRouter, HTTPException

from quantlab.engine import registry
from quantlab.research.experiments import COLUMNS

from . import results as res
from .common import plain

LIMIT = 200
# get_parameter("name", <literal default>): only a number or a quoted string counts; a default computed in code is not shown in the form
GET_PARAMETER = re.compile(r"""get_parameter\(\s*["']([A-Za-z_][A-Za-z0-9_]*)["']\s*,\s*(-?\d+(?:\.\d+)?|"[^"]*"|'[^']*')\s*\)""")
SET_CASH = re.compile(r"set_cash\(\s*([\d_]+(?:\.\d+)?)\s*\)")
SET_BENCHMARK = re.compile(r"""set_benchmark\(\s*["']([A-Za-z.]+)["']\s*\)""")
DEFAULT_CASH, DEFAULT_BENCHMARK = 100_000.0, "SPY"          # the engine's defaults (quantlab/engine/algorithm.py, QuantConnect's too)
START_DATE = re.compile(r"set_start_date\(\s*(\d{4})\s*,\s*(\d{1,2})\s*,\s*(\d{1,2})\s*\)")
READABLE = (".py", ".json")



def _check(name: str) -> None:
    if not registry.NAME.match(name):
        raise HTTPException(400, "Bad strategy name")


def _unregistered(conn, s) -> dict:
    """The row of a live strategy that nobody registered with ql new: the same keys as registry.all_strategies."""
    got = conn.execute("select count(*)::int as n, max(started_at) as latest from experiments "
                       "where kind = 'backtest' and name = %s", (s.id,)).fetchone()
    return {"name": s.id, "title": s.id, "description": s.description, "owner": None, "owner_email": None,
            "created_at": None, "backtests": got["n"], "latest": got["latest"]}


def _with_results(p, row: dict, live: dict) -> dict:
    s = live.get(row["name"])
    return {**row, "live": s is not None, "version": s.version if s else None,
            "latest_result": res.latest(p, s.id) if s else None}


def _code(p, name: str, version: str) -> dict | None:
    """What the Code tab and the Run backtest form need; None when strategies/<name>/ is not in this server's code."""
    d = p.strategies_root / name
    main = d / "main.py"
    if not main.is_file():
        return None
    text = main.read_text(encoding="utf-8", errors="replace")
    params = {m.group(1): (m.group(2) or "").strip().strip("\"'") for m in GET_PARAMETER.finditer(text)}
    try:
        import json
        params.update({k: str(v) for k, v in (json.loads((d / "config.json").read_text()).get("parameters") or {}).items()})
    except (OSError, ValueError):
        pass
    m = START_DATE.search(text)
    start = date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat() if m else None
    cash, bench = SET_CASH.search(text), SET_BENCHMARK.search(text)
    files = sorted(str(f.relative_to(d)) for f in d.rglob("*")
                   if f.is_file() and f.suffix in READABLE and "__pycache__" not in f.parts)
    return {"version": version, "files": files, "parameters": params, "start": start, "today": p.today().isoformat(),
            "cash": float(cash.group(1).replace("_", "")) if cash else DEFAULT_CASH, "cash_set": cash is not None,
            "benchmark": bench.group(1) if bench else DEFAULT_BENCHMARK}


def build(connect, settings, p):
    router = APIRouter(prefix="/team")
    version = settings.code_version          # a git commit, or the Cloud Run revision when the build passed none (the page labels it)

    @router.get("/strategies")
    def strategies():
        live = {s.id: s for s in res.live(p)}
        with connect() as conn:
            rows = registry.all_strategies(conn)
            known = {r["name"] for r in rows}
            rows += [_unregistered(conn, s) for s in live.values() if s.id not in known]
        return {"strategies": plain([_with_results(p, r, live) for r in rows])}

    @router.get("/strategies/{name}")
    def strategy(name: str):
        _check(name)
        live = {s.id: s for s in res.live(p)}
        with connect() as conn:
            row = registry.get(conn, name)
            if row is None:
                if name not in live:
                    raise HTTPException(404, f"{name} is not registered (register it with ql new)")
                row = _unregistered(conn, live[name])
                row.pop("backtests")
                row.pop("latest")
            cols = ", ".join(f"e.{c.strip()}" for c in COLUMNS.split(","))
            runs = conn.execute(f"select {cols}, (c.run_id is not null) as has_curve from experiments e "
                                "left join backtest_curves c on c.run_id = e.run_id "
                                "where e.kind = 'backtest' and e.name = %s order by e.started_at desc limit %s",
                                (name, LIMIT)).fetchall()
        mine = registry.engine_fingerprint()
        for r in runs:
            fp = (r["summary"] or {}).get("engine")
            r["engine_standard"] = None if fp is None else fp == mine
        return {"strategy": plain(_with_results(p, row, live)), "backtests": plain(runs), "code": _code(p, name, version)}

    @router.get("/strategies/{name}/curves")
    def curves(name: str, ids: str):
        want = [i for i in ids.split(",") if i][:10]
        with connect() as conn:
            got = {c["run_id"]: c for c in registry.curves(conn, want)}
            names = {r["run_id"] for r in conn.execute(
                "select run_id from experiments where run_id = any(%s) and name = %s", (want, name)).fetchall()}
        return {"curves": [got[i] for i in want if i in got and i in names]}

    @router.get("/strategies/{name}/results")
    def result_days(name: str):
        _check(name)
        got = res.index(p, name)
        if got is None:
            raise HTTPException(404, f"{name} has no daily results")
        return got

    @router.get("/strategies/{name}/results/{day}")
    def result(name: str, day: date):
        _check(name)
        body = res.read_day(p, name, day)
        if body is None:
            raise HTTPException(404, f"{name} has no result for {day}")
        return body

    return router
