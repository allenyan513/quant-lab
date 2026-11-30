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
    POST /api/team/strategies/{name}/backtests        {start, end, params}: "Run backtest" (run permission). Queues a cloud backtest
                                                      (experiments: status queued, place cloud, requested_by) and hands it to the runner
                                                      (quantlab/runner/); 202 {run_id}. 404 if the strategy is not in this server's code (main),
                                                      400 bad dates or parameters, 409 when you already have one running or the lab has 2 going

The strategy detail also carries `code`: {version (this server's code version: a commit, or the Cloud Run revision), files, parameters (get_parameter defaults and
config.json parameters), start (set_start_date in main.py), today (the latest end date a run may ask for), cash and
benchmark (set_cash / set_benchmark in main.py, else the engine's defaults $100,000 and SPY; cash_set says which)} for the Code tab and the
Run backtest form.

Registration is by the command line ql new; the console cannot change it.
"""
import os
import re
import threading
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from quantlab.engine import registry
from quantlab.research import experiments as E
from quantlab.research.experiments import COLUMNS

from ..identity import require
from . import results as res
from .common import plain

LIMIT = 200
MAX_YEARS = 20                     # longest backtest the site runs
MAX_MINE = 1                       # cloud backtests one person may have queued or running
MAX_ALL = 2                        # cloud backtests the lab may have queued or running (the runner service's max instances)
PARAM = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")
# get_parameter("name", <literal default>): only a number or a quoted string counts; a default computed in code is not shown in the form
GET_PARAMETER = re.compile(r"""get_parameter\(\s*["']([A-Za-z_][A-Za-z0-9_]*)["']\s*,\s*(-?\d+(?:\.\d+)?|"[^"]*"|'[^']*')\s*\)""")
SET_CASH = re.compile(r"set_cash\(\s*([\d_]+(?:\.\d+)?)\s*\)")
SET_BENCHMARK = re.compile(r"""set_benchmark\(\s*["']([A-Za-z.]+)["']\s*\)""")
DEFAULT_CASH, DEFAULT_BENCHMARK = 100_000.0, "SPY"          # the engine's defaults (quantlab/engine/algorithm.py, QuantConnect's too)
START_DATE = re.compile(r"set_start_date\(\s*(\d{4})\s*,\s*(\d{1,2})\s*,\s*(\d{1,2})\s*\)")
READABLE = (".py", ".json")


class RunAsk(BaseModel):
    start: date
    end: date
    params: dict[str, str] = {}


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


def _expire(connect) -> None:
    """Mark cloud runs the runner never finished as failed (its own connection: a refused write must not spoil the caller's)."""
    try:
        with connect() as conn:
            E.expire(conn)
    except Exception:  # noqa: BLE001 -- reading the page matters more than tidying
        pass


def _not_set_up(settings) -> str | None:
    """On Cloud Run (K_SERVICE is set) without a runner service, refuse: teammates' code must never run inside the API, which holds the
    writer database account and the master token. On a laptop a thread in this process is fine."""
    if not settings.runner_url and os.environ.get("K_SERVICE"):
        return "Cloud backtests are not set up on this service yet (no QCLAB_RUNNER_URL)"
    return None


def _launch(settings, run_id: str) -> str | None:
    """Hand the queued run to the runner service, or (no QCLAB_RUNNER_URL: a laptop) run it in a thread here. Returns an error or None."""
    from quantlab import runner
    if settings.runner_url:
        out = runner.start(settings.runner_url, settings.runner_token, run_id)
        return None if out["started"] else out["error"]
    threading.Thread(target=runner.execute, args=(settings, run_id), name=f"backtest-{run_id}", daemon=True).start()
    return None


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
        _expire(connect)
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

    @router.post("/strategies/{name}/backtests", status_code=202, dependencies=[Depends(require("run"))])
    def run_backtest(name: str, ask: RunAsk, request: Request):
        _check(name)
        if _code(p, name, version) is None:
            raise HTTPException(404, f"{name} is not in this server's code: only strategies merged into main can run in the cloud")
        if ask.end < ask.start:
            raise HTTPException(400, "The end date is before the start date")
        if ask.end > p.today():
            raise HTTPException(400, f"The end date is after today ({p.today()})")
        if ask.end - ask.start > timedelta(days=round(MAX_YEARS * 365.25)):
            raise HTTPException(400, f"At most {MAX_YEARS} years per backtest")
        if len(ask.params) > 20 or any(not PARAM.match(k) or len(v) > 200 for k, v in ask.params.items()):
            raise HTTPException(400, "Parameters: at most 20, names of letters, digits and underscores, values up to 200 characters")
        if p.launch_backtest is None and (why := _not_set_up(settings)):
            raise HTTPException(503, why)
        c = request.state.caller
        who = c.email or c.name or c.kind
        _expire(connect)
        run_id = E.new_run_id()
        with connect() as conn:
            if E.active(conn, who) >= MAX_MINE:
                raise HTTPException(409, "You already have a backtest queued or running: wait for it to finish")
            if E.active(conn) >= MAX_ALL:
                raise HTTPException(409, f"{MAX_ALL} backtests are already running in the lab: try again in a few minutes")
            E.record_start(conn, {"run_id": run_id, "kind": "backtest", "name": name, "code_version": settings.code_version,
                                  "where": "cloud", "status": "queued", "requested_by": who,
                                  "params": {"start": ask.start.isoformat(), "end": ask.end.isoformat(),
                                             "params": ask.params, "evaluate": None}})
        error = (p.launch_backtest or (lambda rid: _launch(settings, rid)))(run_id)
        if error is not None:
            with connect() as conn:
                E.record_finish(conn, run_id, "failed", None, error)
            raise HTTPException(503, error)
        return {"run_id": run_id, "status": "queued"}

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
