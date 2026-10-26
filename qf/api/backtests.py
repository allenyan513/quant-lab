"""POST /api/backtests, GET /api/backtests/options: start a backtest from the
pages. The job is run_backtest with the arguments of

    python -m qf backtest NAME --start D --end D [--fill F] [--costs C] [--engine E] [--label L]

so it saves the same run in runs/ and registers the same version in
registry/ as the command line would (docs/web-design.md, principle 2).

Two things would make the page run something the command line would not,
so they refuse instead: qf/ edited, or the store updated, after `qf web`
started (its code and its Data in memory are the old ones; restart it).
strategies/ is reloaded before each run, so an edited strategy file is
picked up without a restart."""

from __future__ import annotations

import importlib
import re
import shlex
import sys

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from qf import paths
from qf.api.strategies import found
from qf.backtest import COSTS, ENGINES, run_backtest
from qf.data.context import Data
from qf.strategy.base import FILLS

router = APIRouter()
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class BacktestIn(BaseModel):
    strategy: str
    start: str                  # YYYY-MM-DD, as typed on the command line: the version hashes the text
    end: str
    fill: str | None = None     # None: the strategy's own
    costs: str = "size"
    engine: str = "loop"
    label: str = ""


def code_stamp() -> float:
    """The newest modification time of qf/'s code."""
    return max(p.stat().st_mtime for p in (paths.ROOT / "qf").rglob("*.py"))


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
    for k in ("start", "end"):
        if not DAY.match(getattr(b, k)):
            raise HTTPException(422, f"{k} is YYYY-MM-DD, not {getattr(b, k)!r}")
    if b.start >= b.end:
        raise HTTPException(422, f"start {b.start} is not before end {b.end}")
    if b.fill not in (None, *FILLS):
        raise HTTPException(422, f"fill is one of {', '.join(FILLS)}, not {b.fill!r}")
    if b.costs not in COSTS:
        raise HTTPException(422, f"costs is one of {', '.join(COSTS)}, not {b.costs!r}")
    if b.engine not in ENGINES:
        raise HTTPException(422, f"engine is one of {', '.join(ENGINES)}, not {b.engine!r}")
    if code_stamp() != app.state.code_stamp:
        raise HTTPException(409, "qf/ 的代码在 qf web 启动以后改过：重启 python -m qf web 再发起（--dev 会自动重启）")
    if app.state.data.store.version() != app.state.store_version:
        raise HTTPException(409, "数据仓库在 qf web 启动以后更新过：重启 python -m qf web 再发起")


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
