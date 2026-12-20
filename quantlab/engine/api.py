"""run_algorithm: run a strategy and write the run directory.

A strategy is a folder with entry point main.py. On load the folder is put at the front of sys.path, so `import grades` inside the same folder
works; when the run ends those modules are removed from sys.modules, so same-named modules of two strategies do not contaminate each other.
"""
from __future__ import annotations

import importlib
import inspect
import json
import sys
from datetime import date
from pathlib import Path

from quantlab.core import settings as settings_mod
from quantlab.core.errors import NotSupported
from quantlab.data import calendar as cal
from quantlab.data.store import Store

from .algorithm import Algorithm
from .loop import Engine
from .objectstore import ObjectStore
from .paper import state
from .results import Results, RunResult, new_run_id

STRATEGIES = settings_mod.REPO / "strategies"

__all__ = ["RunResult", "live_run", "resolve_project", "run_algorithm"]


def resolve_project(project: str | Path) -> Path:
    """The strategy folder (with main.py in it), or a name under strategies/."""
    p = Path(project)
    for cand in (p, STRATEGIES / str(project)):
        if (cand / "main.py").is_file():
            return cand.resolve()
    raise FileNotFoundError(f"cannot find strategy {project}: it is neither a folder with a main.py nor a name under {STRATEGIES}")


def _config_params(project_dir: Path) -> dict[str, str]:
    f = project_dir / "config.json"
    if not f.is_file():
        return {}
    params = json.loads(f.read_text(encoding="utf-8")).get("parameters") or {}
    return {str(k): str(v) for k, v in params.items()}


def _module_names(project_dir: Path) -> set[str]:
    names = {p.stem for p in project_dir.glob("*.py")}
    names |= {p.name for p in project_dir.iterdir() if p.is_dir() and (p / "__init__.py").is_file()}
    return names


class _Loaded:
    """Put the strategy folder on sys.path, import main, find the Algorithm subclass; restore everything on exit."""

    def __init__(self, project_dir: Path):
        self.dir = project_dir
        self.names = _module_names(project_dir)
        self.saved: dict = {}

    def __enter__(self) -> type[Algorithm]:
        for n in list(sys.modules):
            if n.split(".")[0] in self.names:
                self.saved[n] = sys.modules.pop(n)        # a same-named module imported elsewhere: move it aside first, put it back at the end
        sys.path.insert(0, str(self.dir))
        importlib.invalidate_caches()
        main = importlib.import_module("main")
        found = [c for _, c in inspect.getmembers(main, inspect.isclass)
                 if issubclass(c, Algorithm) and c is not Algorithm and c.__module__ == main.__name__]
        if not found:
            raise TypeError(f"{self.dir / 'main.py'} has no subclass of Algorithm")
        if len(found) > 1:
            raise TypeError(f"{self.dir / 'main.py'} has {len(found)} subclasses of Algorithm: "
                            f"{[c.__name__ for c in found]}; there must be exactly one")
        return found[0]

    def __exit__(self, *exc) -> None:
        for n in list(sys.modules):
            if n.split(".")[0] in self.names:
                del sys.modules[n]
        sys.modules.update(self.saved)
        try:
            sys.path.remove(str(self.dir))
        except ValueError:
            pass


def run_algorithm(project: str | Path, *, store: Store, start: date, end: date,
                  params: dict[str, str] | None = None, live_mode: bool = False,
                  run_dir: Path | None = None, objects_dir: Path | None = None,
                  run_id: str | None = None, on_day=None, where: str | None = None,
                  paper: bool = False, initial: dict | None = None, live_open: date | None = None, opened: bool = False,
                  kind: str | None = None) -> RunResult:
    """Run a strategy. project: the strategy folder (with main.py in it) or its name (looked up under strategies/).
    start, end: the first and last trading day the algorithm clock passes. Daily production is start == end == rating day, live_mode=True.
    (Extension: start / end can be None, in which case the ones set by set_start_date / set_end_date in the algorithm are used.)
    run_dir defaults to <data_root>/runs/<run_id>/; objects_dir defaults to <data_root>/objects/<project name>/.
    If the algorithm raises: status="failed", error holds the exception message, and the products already written are kept.
    If an unimplemented interface (NotSupported) is called: run.json is recorded as failed, then it is raised anyway -- this is for the strategy writer to fix, not swallowed.
    on_day(done, total, day): called after each trading day (ql backtest writes the progress to the run's row with it). where: written to run.json
    (default "local").
    paper=True: a paper-rules run (engine/paper.py; ql admin paper try, and live_run below): live_mode for the algorithm, training allowed,
    objects in the run directory, and paper.json written at the end. initial: the account a previous segment left ({"cash", "positions"}).
    live_open, opened, kind: a live run; call live_run below rather than passing them."""
    project_dir = resolve_project(project)
    run_id = run_id or new_run_id()
    run_dir = Path(run_dir or store.root / "runs" / run_id)
    objects_dir = Path(objects_dir or store.root / "objects" / project_dir.name)
    params = {**_config_params(project_dir), **{str(k): str(v) for k, v in (params or {}).items()}}
    settings = settings_mod.load()
    live_mode = live_mode or paper
    kind = kind or ("paper" if paper else "live" if live_mode else "backtest")
    results = Results(run_dir, run_id, kind=kind, name=project_dir.name,
                      params=params, start=start, end=end, data_version=store.version, data=store.provenance(),
                      code_version=settings.code_version, where=where or "local")
    if (live_mode and not paper) or live_open is not None:
        objects = ObjectStore(objects_dir, [objects_dir])
    else:
        objects = ObjectStore(run_dir / "objects", [objects_dir])
    engine = None
    try:
        with _Loaded(project_dir) as cls:
            engine = Engine(cls(), store, start, end, live_mode, results, objects, params, paper=paper, initial=initial,
                            live_open=live_open, opened=opened)
            engine.on_day = on_day
            engine.run()
        return _finish(results, engine, objects, live_mode, "completed")
    except NotSupported as e:
        _finish(results, engine, objects, live_mode, "failed", error=f"{e}")
        raise
    except Exception as e:  # noqa: BLE001 -- the strategy's own error: the run is recorded as failed with it
        return _finish(results, engine, objects, live_mode, "failed", error=repr(e))


def live_run(project: str | Path, *, store: Store, last: date, account: dict | None, objects_dir: Path, kind: str = "paper",
             opened: bool = False, params: dict[str, str] | None = None, run_dir: Path | None = None,
             run_id: str | None = None) -> RunResult:
    """One live run, as QuantConnect restarts a live algorithm (2026-12-20): ql paper and ql live run a strategy this way once a
    trading day, once the data reaches `last` (T). Nothing is replayed from the account's first day: the strategy starts fresh, and
    rebuilds its state from set_warm_up and its object store, which lives on between runs (objects_dir).

        initialize -> the account is seeded -> warm-up: set_warm_up's days, then the account's days up to T's open
        -> on_warmup_finished at T's open -> T from the open -> D's events before its open (D = the trading day after T) -> stop.

    account: {"cash", "positions": [{"sid", "quantity", "avg_price", "price"?}], "orders": [{"order_id", "sid", "quantity", "tag",
             "placed"}] (left for the next open), "next_order_id", "as_of"}: a paper account at the close of as_of (default T-1).
             From the day after as_of the broker trades: the orders left fill at the next open, and each close marks the account
             and charges that night's interest and borrow fees, as an unbroken run would. Days before T are days the strategy
             missed (a laptop that slept): it warms up through them, so it places no orders on them, as a live algorithm that
             was down places none.
    opened=True: the account is as it is now, already after T's open, so T's open is not simulated (no fills, no corporate
             actions) and T's close charges no interest: a real broker's account, or a new paper account opened at T's close
             (account None: set_cash's cash).
    kind: "paper" or "live", written to run.json. paper.json in the run directory holds the result (engine/paper.py state):
    the account at each close from the start through T, the fills, and in open_orders the orders for D's open."""
    start = last
    if not opened:
        as_of = date.fromisoformat(str(account["as_of"])) if account.get("as_of") else cal.prev_session(last)
        if as_of >= last:
            raise ValueError(f"the account is at the close of {as_of}; a live run through {last} needs one from before it")
        account, start = {**account, "as_of": as_of}, cal.next_session(as_of)
    return run_algorithm(project, store=store, start=start, end=cal.next_session(last), params=params, run_dir=run_dir,
                         objects_dir=objects_dir, run_id=run_id, where="local", paper=True, initial=account,
                         live_open=last, opened=opened, kind=kind)


def _finish(results: Results, engine: Engine | None, objects: ObjectStore, live_mode: bool, status: str,
            error: str | None = None) -> RunResult:
    extra = {}
    if engine is not None:
        try:
            extra.update(engine.trading_report())
        except Exception as e:  # noqa: BLE001 -- statistics that cannot be computed should not turn a finished backtest into a failure
            engine.log("ERROR", f"Engine: could not compute the trading statistics: {e!r}")
    if results.insight_days:
        extra["Insight Days"] = str(len(results.insight_days))
    if engine is not None and engine.paper and status == "completed":
        (results.run_dir / "paper.json").write_text(json.dumps(state(engine), ensure_ascii=False, default=str), encoding="utf-8")
    if error is not None and engine is not None:
        engine.log("ERROR", f"Engine: run failed: {error}")
    return results.finish(status, error=error, extra=extra)
