"""Strategies: the folders in this server's strategies/ (quantlab/engine/registry.py; 2026-11-29). A laptop's site lists its working copy, the
online site lists main's, so a strategy shows online once it is merged. The folder name is the strategy's name (no display title since
2026-12-01). The console's left side lists them; click one to see its code, backtests and, with outputs on (quantlab/outputs.py), its
daily result files.

    GET  /api/team/strategies            every strategy folder: name, author (owner, owner_email), description (from config.json),
                                         outputs (outputs.enabled), config_error (why its config.json is refused, else null), number of
                                         backtests, latest one; version (with outputs on, else null). No result files are read here
                                         (2026-12-01: they were a bucket download per strategy on every call; the Outputs tab reads
                                         them below)
    GET  /api/team/strategies/{name}     one strategy (the same fields), and each backtest (experiments, kind = backtest, name = strategy
                                         name), newest first, with statistics (summary.statistics: annualized return, Sharpe, max drawdown ...),
                                         has_curve (equity curve uploaded), engine_standard (the engine is the same as this server's code; old
                                         backtests without a recorded fingerprint are null) and code_same (the strategy's code is the same as
                                         this server's folder: summary.code against registry.code_fingerprint; null when not recorded).
                                         404 when the folder is not in this server's code, even if backtests of it exist (they show once it is).
                                         Plus config: {outputs {enabled, schedule, format, horizon}, paper_trade {enabled}, live_trade
                                         {enabled}} from config.json (engine/strategy_config.py), null when it is refused
    GET  /api/team/strategies/{name}/curves?ids=a,b   the equity curves (backtest_curves) of these backtests, overlaid for comparison
    GET  /api/team/strategies/{name}/results          results/<name>/index.json: {strategy, version, latest, days: [...]}; 404 if none
    GET  /api/team/strategies/{name}/results/{date}   results/<name>/<date>.json exactly as written (format 1, quantlab/outputs.py); 404 if none

The strategy detail also carries `code`: {version (this server's code version: a commit, or the Cloud Run revision), files, parameters (get_parameter defaults and
config.json parameters), start (set_start_date in main.py), today, cash and benchmark (set_cash / set_benchmark in main.py, else the engine's
defaults $100,000 and SPY; cash_set says which)} for the Code tab and the About panel.
"""
import re
from datetime import date

from fastapi import APIRouter, HTTPException

from quantlab.engine import registry, strategy_config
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


def _with_results(p, row: dict, out: dict) -> dict:
    s = out.get(row["name"])
    return {**row, "version": s.version if s else None}


def _config(p, name: str) -> dict | None:
    """The sections of config.json that say how the platform runs the strategy; None when the reader refuses it."""
    try:
        c = strategy_config.load(p.strategies_root / name)
    except strategy_config.ConfigError:
        return None
    return {"outputs": {"enabled": c.outputs.enabled, "schedule": c.outputs.schedule, "format": c.outputs.format,
                        "horizon": c.outputs.horizon},
            "paper_trade": {"enabled": c.paper_trade.enabled}, "live_trade": {"enabled": c.live_trade.enabled}}


def _code(p, name: str, version: str) -> dict | None:
    """What the Code tab and the Run backtest form need; None when strategies/<name>/ is not in this server's code."""
    d = p.strategies_root / name
    main = d / "main.py"
    if not main.is_file():
        return None
    text = main.read_text(encoding="utf-8", errors="replace")
    params = {m.group(1): (m.group(2) or "").strip().strip("\"'") for m in GET_PARAMETER.finditer(text)}
    try:
        params.update(strategy_config.load(d).parameters)
    except strategy_config.ConfigError:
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
        out = {s.id: s for s in res.with_outputs(p)}
        rows = registry.all_strategies(p.strategies_root)
        with connect() as conn:
            counts = {r["name"]: r for r in conn.execute(
                "select name, count(*)::int as backtests, max(started_at) as latest from experiments "
                "where kind = 'backtest' and name = any(%s) group by name", ([r["name"] for r in rows],)).fetchall()}
        rows = [{**r, "backtests": counts.get(r["name"], {}).get("backtests", 0), "latest": counts.get(r["name"], {}).get("latest")}
                for r in rows]
        return {"strategies": plain([_with_results(p, r, out) for r in rows])}

    @router.get("/strategies/{name}")
    def strategy(name: str):
        _check(name)
        row = registry.info(name, p.strategies_root)
        if row is None:
            raise HTTPException(404, f"{name} is not in this site's code (strategies/{name}/main.py)")
        out = {s.id: s for s in res.with_outputs(p)}
        with connect() as conn:
            cols = ", ".join(f"e.{c.strip()}" for c in COLUMNS.split(","))
            runs = conn.execute(f"select {cols}, (c.run_id is not null) as has_curve from experiments e "
                                "left join backtest_curves c on c.run_id = e.run_id "
                                "where e.kind = 'backtest' and e.name = %s order by e.started_at desc limit %s",
                                (name, LIMIT)).fetchall()
        engine, code = registry.engine_fingerprint(), registry.code_fingerprint(p.strategies_root / name)
        for r in runs:
            got = r["summary"] or {}
            r["engine_standard"] = None if got.get("engine") is None else got["engine"] == engine
            r["code_same"] = None if got.get("code") is None else got["code"] == code
        return {"strategy": plain(_with_results(p, row, out)), "backtests": plain(runs), "code": _code(p, name, version),
                "config": _config(p, name)}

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
