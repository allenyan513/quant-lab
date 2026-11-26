"""Registered strategies (quantlab/engine/registry.py, 2026-11-26): the console's left side lists everyone's strategies; click one to see each backtest.

    GET  /api/team/strategies            all registered strategies: name, display name, author, description, number of backtests, latest one
    GET  /api/team/strategies/{name}     one strategy: registration info, each backtest (experiments, kind = backtest, name = strategy name),
                                         newest first, with statistics (summary.statistics: annualized return, Sharpe, max drawdown ...),
                                         has_curve (equity curve uploaded), engine_standard (the engine is the same as this server's code:
                                         online runs main, so seen online it means "same as main"; old backtests without a recorded fingerprint are null)
    GET  /api/team/strategies/{name}/curves?ids=a,b   the equity curves (backtest_curves) of these backtests, overlaid for comparison

Registration is by the command line ql new; the console cannot change it.
"""
from fastapi import APIRouter, HTTPException

from quantlab.engine import registry
from quantlab.research.experiments import COLUMNS

from .common import plain

LIMIT = 200


def build(connect, settings, p):
    router = APIRouter(prefix="/team")

    @router.get("/strategies")
    def strategies():
        with connect() as conn:
            rows = registry.all_strategies(conn)
        return {"strategies": plain(rows)}

    @router.get("/strategies/{name}")
    def strategy(name: str):
        with connect() as conn:
            row = registry.get(conn, name)
            if row is None:
                raise HTTPException(404, f"{name} is not registered (register it with ql new)")
            cols = ", ".join(f"e.{c.strip()}" for c in COLUMNS.split(","))
            runs = conn.execute(f"select {cols}, (c.run_id is not null) as has_curve from experiments e "
                                "left join backtest_curves c on c.run_id = e.run_id "
                                "where e.kind = 'backtest' and e.name = %s order by e.started_at desc limit %s",
                                (name, LIMIT)).fetchall()
        mine = registry.engine_fingerprint()
        for r in runs:
            fp = (r["summary"] or {}).get("engine")
            r["engine_standard"] = None if fp is None else fp == mine
        return {"strategy": plain(row), "backtests": plain(runs)}

    @router.get("/strategies/{name}/curves")
    def curves(name: str, ids: str):
        want = [i for i in ids.split(",") if i][:10]
        with connect() as conn:
            got = {c["run_id"]: c for c in registry.curves(conn, want)}
            names = {r["run_id"] for r in conn.execute(
                "select run_id from experiments where run_id = any(%s) and name = %s", (want, name)).fetchall()}
        return {"curves": [got[i] for i in want if i in got and i in names]}

    return router
