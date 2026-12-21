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

from .algorithm import Algorithm, StopAlgorithm
from .loop import Engine
from .objectstore import ObjectStore
from .paper import state
from .results import Results, RunResult, new_run_id

STRATEGIES = settings_mod.REPO / "strategies"

__all__ = ["LiveSession", "RunResult", "live_run", "open_live", "resolve_project", "run_algorithm"]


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
                  paper: bool = False, initial: dict | None = None, kind: str | None = None) -> RunResult:
    """Run a strategy. project: the strategy folder (with main.py in it) or its name (looked up under strategies/).
    start, end: the first and last trading day the algorithm clock passes. Daily production is start == end == rating day, live_mode=True.
    (Extension: start / end can be None, in which case the ones set by set_start_date / set_end_date in the algorithm are used.)
    run_dir defaults to <data_root>/runs/<run_id>/; objects_dir defaults to <data_root>/objects/<project name>/.
    If the algorithm raises: status="failed", error holds the exception message, and the products already written are kept.
    If an unimplemented interface (NotSupported) is called: run.json is recorded as failed, then it is raised anyway -- this is for the strategy writer to fix, not swallowed.
    on_day(done, total, day): called after each trading day (ql backtest writes the progress to the run's row with it). where: written to run.json
    (default "local").
    paper=True: a paper-trading replay (engine/paper.py, called by quantlab/live/paper.py): live_mode for the algorithm, training allowed,
    objects in the run directory, and paper.json written at the end. initial: the account a previous segment left ({"cash", "positions"}).
    kind: what run.json says the run is (default: paper, live or backtest, from the above). A strategy kept running day after
    day (ql paper, ql live) is a LiveSession, below."""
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
    if live_mode and not paper:
        objects = ObjectStore(objects_dir, [objects_dir])
    else:
        objects = ObjectStore(run_dir / "objects", [objects_dir])
    engine = None
    try:
        with _Loaded(project_dir) as cls:
            engine = Engine(cls(), store, start, end, live_mode, results, objects, params, paper=paper, initial=initial)
            engine.on_day = on_day
            engine.run()
        return _finish(results, engine, objects, live_mode, "completed")
    except NotSupported as e:
        _finish(results, engine, objects, live_mode, "failed", error=f"{e}")
        raise
    except Exception as e:  # noqa: BLE001 -- the strategy's own error: the run is recorded as failed with it
        return _finish(results, engine, objects, live_mode, "failed", error=repr(e))


class LiveSession:
    """A strategy kept running (2026-12-20), as QuantConnect keeps a live algorithm in memory: what a `ql paper` or `ql live`
    node holds. The days are the engine's own (loop.Engine), run one at a time as the data arrives, so the strategy keeps
    everything it has in memory from one day to the next, and trades as one unbroken run of the same days does.

        begin()          initialize -> warm-up (set_warm_up's days before `day`) -> `day`'s events before its open.
                         A new account (resume=False): exactly how a backtest from `day` begins: on_warmup_finished at 00:00,
                         and what those events order waits for `day`'s open.
                         An account that goes on (resume=True): the strategy starts fresh after a restart. Those events ran
                         before it and their orders are in the account, so they are replayed as warm-up (orders refused), and
                         on_warmup_finished runs at `day`'s open.
        advance(store)   the data reaches `next_open`: that day from its open (the waiting orders fill) to its close, then
                         the next day's events before its open. Once for each day the data has -> state(), the account now
        close()          on_end_of_algorithm; run.json and paper.json are written -> RunResult

    A session that ends (the process stopped, the code changed) is not picked up again: a new one resumes from the account
    it left, and rebuilds what it can from set_warm_up and the object store, which lives on (objects_dir).
    The strategy's modules stay loaded (as `main` and its neighbours, _Loaded) until the session is closed: open one session
    at a time in a process, or close them in the reverse order.

    account: None for a new account (the cash set_cash gives), or {"cash", "positions": [{"sid", "quantity", "avg_price",
             "price"?}], "orders": [{"order_id", "sid", "quantity", "tag", "placed"}] (waiting for `day`'s open),
             "next_order_id"}: the account at the close before `day` (`day`'s close then charges that night's interest and
             borrow fees, as an unbroken run would).
    opened (with resume): the account is already after `day`'s open, so that open is not simulated (no fills, no corporate
             actions) and `day`'s close charges no interest: a real broker's account as it is now.
    kind: "paper" or "live", written to run.json. If the strategy raises, the session is closed as failed (`result`) and the
    error is raised on; quit() closes it as completed (`stopped` is then True)."""

    def __init__(self, project: str | Path, *, store: Store, day: date, account: dict | None, objects_dir: Path,
                 resume: bool = False, opened: bool = False, kind: str = "paper", params: dict[str, str] | None = None,
                 run_dir: Path | None = None, run_id: str | None = None):
        if opened and not resume:
            raise ValueError("opened=True is for an account that goes on (resume=True)")
        if resume and account is None:
            raise ValueError("resume=True needs the account to go on from")
        self.project_dir = resolve_project(project)
        run_id = run_id or new_run_id()
        self.params = {**_config_params(self.project_dir), **{str(k): str(v) for k, v in (params or {}).items()}}
        self.results = Results(Path(run_dir or store.root / "runs" / run_id), run_id, kind=kind, name=self.project_dir.name,
                               params=self.params, start=day, end=day, data_version=store.version, data=store.provenance(),
                               code_version=settings_mod.load().code_version, where="local")
        self.objects = ObjectStore(Path(objects_dir), [Path(objects_dir)])
        if resume and not opened:
            account = {**account, "as_of": cal.prev_session(day)}     # the close before: `day`'s close charges that night's interest
        self._start = (store, day, account, resume, opened)
        self._loaded = _Loaded(self.project_dir)
        self.engine: Engine | None = None
        self.result: RunResult | None = None           # set once the session is closed
        self.stopped = False                           # the algorithm called quit()
        self._ending = False

    @property
    def next_open(self) -> date:
        """The day the session waits for: its events before the open have run, and their orders fill at its open."""
        return self.engine.sessions[-1]

    def begin(self) -> LiveSession:
        self._run(self._begin)
        return self

    def _begin(self) -> None:
        store, day, account, resume, opened = self._start
        cls = self._loaded.__enter__()
        self.engine = Engine(cls(), store, day, day, True, self.results, self.objects, self.params, paper=True,
                             initial=account, live_open=day if resume else None, opened=opened)
        self.engine.live_begin()

    def advance(self, store: Store, real: dict | None = None) -> dict:
        """One more day, the one `next_open` names: `store` holds its data now. -> state().
        real (ql live): that day's open happened at a real broker; its account now and its executions at that open
        ({"cash", "positions", "fills"}: engine/paper.py PaperBroker.real_open) are taken instead of a simulated open."""
        if self.result is not None:
            raise RuntimeError(f"the session is closed ({self.result.status})")
        self._run(lambda: self.engine.live_step(store, real))
        return self.state()

    def rest(self) -> None:
        """Let go of the data read so far (the store's DuckDB connection and the portal's caches: a day's work holds a
        gigabyte); the strategy and the account stay. For the hours a node sleeps between two days: the next advance reads
        what it needs again."""
        if self.engine is not None:
            self.engine.use(self.engine.store)        # new, empty caches (this reads the calendar) ...
            self.engine.store.close()                 # ... then the connection that read it all

    def state(self) -> dict:
        """The account now, as engine/paper.py state() gives it: every day so far, the fills, the orders waiting for next_open."""
        return state(self.engine)

    def close(self) -> RunResult:
        if self.result is None and self.engine is not None and not self._ending:
            self._ending = True
            self._run(self.engine.live_end)
        if self.result is None:
            self._closed("completed")
        return self.result

    def _run(self, call) -> None:
        try:
            call()
        except StopAlgorithm:
            self.engine.log("LOG", "Engine: the algorithm called quit(); the session ends")
            self.stopped = True
            self.close()
        except NotSupported as e:
            self._closed("failed", error=f"{e}")
            raise
        except Exception as e:
            self._closed("failed", error=repr(e))
            raise

    def _closed(self, status: str, error: str | None = None) -> None:
        self.result = _finish(self.results, self.engine, self.objects, True, status, error=error)
        self._loaded.__exit__(None, None, None)


def open_live(project: str | Path, **kw) -> LiveSession:
    """A LiveSession, begun (see it for the arguments): the strategy waits for the data of `next_open`."""
    return LiveSession(project, **kw).begin()


def live_run(project: str | Path, *, store: Store, last: date, account: dict, objects_dir: Path, kind: str = "paper",
             opened: bool = False, params: dict[str, str] | None = None, run_dir: Path | None = None,
             run_id: str | None = None) -> RunResult:
    """One day of a LiveSession, begun and closed at once (2026-12-20): the strategy starts fresh from `account` (resume=True),
    warms up, trades T (`last`, which the data must reach) from its open, places D's orders (D = the trading day after), and
    ends. paper.json in the run directory holds the result (engine/paper.py state): the account at T's close, T's fills, and
    in open_orders the orders for D's open. account, opened, kind: as LiveSession's, with T as its `day`.
    If the algorithm raises: status="failed" (NotSupported is raised anyway), as run_algorithm."""
    session = LiveSession(project, store=store, day=last, account=account, objects_dir=objects_dir, resume=True, opened=opened,
                          kind=kind, params=params, run_dir=run_dir, run_id=run_id)
    try:
        session.begin().advance(store)
        return session.close()
    except NotSupported:
        raise
    except Exception:  # noqa: BLE001 -- the strategy's own error: the run is recorded as failed with it
        return session.result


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
