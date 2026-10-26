"""POST /api/backtests, GET /api/backtests/options: start a backtest from the
pages. The job is run_backtest with the arguments of

    python -m qf backtest NAME --start D --end D [--fill F] [--costs C] [--engine E] [--label L]

so it saves the same run in runs/ and registers the same version in
registry/ as the command line would (docs/web-design.md, principle 2).

It refuses when qf/ was edited or the store updated after `qf web` started
(jobs.check_unchanged). strategies/ is reloaded before each run, so an
edited strategy file is picked up without a restart."""

from __future__ import annotations

import importlib
import shlex
import sys

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from qf.api.jobs import check_period, check_unchanged
from qf.api.strategies import found
from qf.backtest import COSTS, ENGINES, run_backtest
from qf.data.context import Data
from qf.strategy.base import FILLS

router = APIRouter()


class BacktestIn(BaseModel):
    strategy: str
    start: str                  # YYYY-MM-DD, as typed on the command line: the version hashes the text
    end: str
    fill: str | None = None     # None: the strategy's own
    costs: str = "size"
    engine: str = "loop"
    label: str = ""


def command(b: BacktestIn) -> str:
    parts = ["python -m qf backtest", b.strategy, "--start", b.start, "--end", b.end]
    if b.fill:
        parts += ["--fill", b.fill]
    if b.costs != "size":
        parts += ["--costs", b.costs]
    if b.engine != "loop":
        parts += ["--engine", b.engine]
    if b.label:
        parts += ["--label", shlex.quote(b.label)]
    return " ".join(parts)


def fresh(name: str):
    """The strategy as its file reads now (the registry hashes the file on disk)."""
    for mod in [m for k, m in list(sys.modules.items()) if k.startswith("strategies.")]:
        importlib.reload(mod)
    return found()[name]()


def engine_data(app) -> Data:
    """The pages' Data when it can run the simulator (the default), else one
    on the same store, made once."""
    d: Data = app.state.data
    if d.engine:
        return d
    if getattr(app.state, "engine_data", None) is None:
        app.state.engine_data = Data(d.store, engine=True, universe=d.universe)
    return app.state.engine_data


def check(b: BacktestIn, app) -> None:
    if b.strategy not in found():
        raise HTTPException(404, f"no strategy named {b.strategy!r} in strategies/")
    check_period(b.start, b.end)
    if b.fill not in (None, *FILLS):
        raise HTTPException(422, f"fill is one of {', '.join(FILLS)}, not {b.fill!r}")
    if b.costs not in COSTS:
        raise HTTPException(422, f"costs is one of {', '.join(COSTS)}, not {b.costs!r}")
    if b.engine not in ENGINES:
        raise HTTPException(422, f"engine is one of {', '.join(ENGINES)}, not {b.engine!r}")
    check_unchanged(app)


def backtest(app, b: BacktestIn) -> dict:
    run = run_backtest(fresh(b.strategy), b.start, b.end, costs=COSTS[b.costs](), fill=b.fill, engine=b.engine,
                       label=b.label, data=engine_data(app), save=False)
    run.save(app.state.runs)
    t = run.trials
    return {"run": run.id, "family": t["family"], "version": t["version"], "versions": t["versions"], "runs": t["runs"]}


@router.get("/backtests/options")
def options(request: Request) -> dict:
    s = request.app.state.data.calendar.sessions()
    return {"fills": list(FILLS), "costs": list(COSTS), "engines": list(ENGINES),
            "sessions": {"first": f"{s[0]:%Y-%m-%d}", "last": f"{s[-1]:%Y-%m-%d}"}}


@router.post("/backtests", status_code=202)
def start(b: BacktestIn, request: Request) -> dict:
    app = request.app
    check(b, app)
    jobs = app.state.jobs
    return jobs.view(jobs.submit("backtest", b.model_dump(), command(b), lambda: backtest(app, b)))
