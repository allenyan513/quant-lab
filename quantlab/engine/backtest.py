"""One backtest, run and recorded: what `ql backtest` does (on a laptop; the site runs no backtests since 2026-11-29).

    run_and_record(settings, project, store=..., start=None, end=None) -> (RunResult, exit code)

Steps: register the run in experiments (kind = backtest) -> run_algorithm -> (models trained inside the strategy: in-sample against
out-of-sample, research/evaluate.py evaluate_training) -> report.html in the run directory (engine/report.py, opens offline) ->
statistics and the engine fingerprint into the summary -> finish the row -> the equity curve into backtest_curves -> upload the
run directory to the bucket. With no database configured, one that can't be reached (checked once, up front, with a short
timeout: on one laptop offline is normal, 2026-12-03), or a run directory given outside the data directory (register=False),
only the local run directory is written. The database and the upload only warn when they fail: the backtest itself is done.
"""
from __future__ import annotations

import time
from datetime import date
from pathlib import Path

from quantlab.data.store import Store

PROGRESS_EVERY = 5.0        # seconds between two progress writes
# Off since 2026-12-03 (Allen): for now QuantLab is worked on one laptop, so `ql backtest` writes only the local run folder
# and its report.html. It records nothing in the database and uploads nothing, and prints no dashboard link. True brings
# all of that back as it was (the register=True path below is unchanged and still tested).
SHARE = False


def run_and_record(settings, project: str | Path, *, store: Store, start: date | None, end: date | None,
                   params: dict[str, str] | None = None, run_id: str | None = None, register: bool = True,
                   run_dir: Path | None = None, objects_dir: Path | None = None, evaluate: int | None = None,
                   where: str | None = None, requested_by: str | None = None, report=print, on_day=None):
    """Returns (RunResult, exit code: 0 completed, 1 failed). Called by ql backtest on a laptop; the window comes from the
    strategy's code (start / end stay None). where: default local.
    requested_by: who ran it (ql backtest records the git email). report: where the warnings go.
    on_day(done, total, day): also called after each trading day, besides the progress written to the run's row (ql backtest's progress bar)."""
    from quantlab.research import experiments as E

    from . import registry
    from .api import run_algorithm

    register = register and settings.database_url is not None and _reachable(settings, report)
    run_id = run_id or E.new_run_id()
    name = Path(project).name
    where = where or "local"
    params = dict(params or {})
    if register:
        asked = {"start": start, "end": end, "params": params, "evaluate": evaluate}
        _record(settings, report, E.record_start, {
            "run_id": run_id, "kind": "backtest", "name": name, "params": E._jsonable(asked),
            "code_version": settings.code_version, "data_version": store.version, "where": where, "status": "running",
            "requested_by": requested_by})
    hooks = [h for h in (_Progress(settings, run_id, report) if register else None, on_day) if h is not None]

    def each_day(done: int, total: int, day: date) -> None:
        for hook in hooks:
            hook(done, total, day)

    result = run_algorithm(project, store=store, start=start, end=end, params=params, run_dir=run_dir,
                           objects_dir=objects_dir, run_id=run_id, on_day=each_day if hooks else None, where=where)
    code = 0 if result.status == "completed" else 1
    summary, error = None, result.error
    if evaluate and result.status == "completed":
        try:
            from quantlab.research.evaluate import evaluate_run
            summary = evaluate_run(result.run_dir, store, horizon=evaluate)
            report("Evaluation: " + ", ".join(f"{k} {v}" for k, v in summary.items() if k != "checks"))
        except (ImportError, ValueError) as e:
            report(f"Evaluation failed: {e}")
            error, code = f"Evaluation failed: {e}", 1
    trained = _evaluate_training(result, store, project, report) if result.status == "completed" else None
    try:
        from .report import write as write_report
        write_report(result.run_dir)
    except Exception as e:  # noqa: BLE001 -- the report is a view of the run: never fail the backtest over it
        report(f"Could not write report.html ({type(e).__name__}: {e})")
    if trained is not None:
        summary = {**(summary or {}), "training": trained}
    if register:
        # the backtest's statistics (annual return, Sharpe, max drawdown ...) and the engine fingerprint go into the summary, and the
        # equity curve into its own table: the strategy page reads them directly (2026-11-26)
        # code: the strategy folder's fingerprint, so a site can tell a backtest of code it does not have (2026-11-29)
        folder = Path(project) if Path(project).is_dir() else registry.STRATEGIES / name
        summary = {**(summary or {}), "statistics": dict(result.statistics), "engine": registry.engine_fingerprint(),
                   "code": registry.code_fingerprint(folder)}
        _record(settings, report, E.record_finish, run_id, "failed" if code else "completed", E._jsonable(summary), error or None)
        curve = registry.curve_of(result.run_dir)
        if curve is not None:
            _record(settings, report, registry.save_curve, run_id, curve)
        from quantlab.data import mirror
        try:
            mirror.upload(settings, result.run_dir)
        except Exception as e:  # noqa: BLE001 -- a failed upload only warns; the backtest itself is done
            report(f"Could not upload the run directory to the source of truth ({type(e).__name__}: {e}): "
                   "the console's run page will not show its charts and log")
    return result, code


def _reachable(settings, report) -> bool:
    """One quick connection before the run, so an offline laptop gets one line instead of a warning at every step."""
    try:
        import psycopg
        with psycopg.connect(settings.db_url(), connect_timeout=5) as conn:
            conn.execute("select 1")
        return True
    except Exception as e:  # noqa: BLE001
        report(f"The database can't be reached ({type(e).__name__}): this backtest is kept on this laptop only")
        return False


def _evaluate_training(result, store: Store, project, report) -> dict | None:
    """A run that trained models inside the strategy (run.json "training"): each model's in-sample against out-of-sample
    (research/evaluate.py evaluate_training), printed as a table. Failing only warns: the backtest itself is done."""
    import json
    run = json.loads((Path(result.run_dir) / "run.json").read_text(encoding="utf-8"))
    if not run.get("training"):
        return None
    try:
        from quantlab.research.evaluate import evaluate_training
        res = evaluate_training(result.run_dir, store, project=project)
    except Exception as e:  # noqa: BLE001
        report(f"Could not compare the trained models in and out of sample ({type(e).__name__}: {e})")
        return None
    fmt = lambda v: "-" if v is None else f"{v:+.2f}"  # noqa: E731
    report("Trained models: in sample (the rows it learned from) against out of sample (the days it then scored), "
           "top 10% beating the median stock, pp")
    for m in res["models"]:
        note = f"  ({m['note']})" if m["note"] else ""
        report(f"  {m['trained_on']}  learned {m['first']} to {m['last']}  in {fmt(m['in_sample'])}  "
               f"out {fmt(m['out_of_sample'])}{note}")
    report(f"  all days out of sample: {fmt(res['out_of_sample']['main'])} over {res['out_of_sample']['days']} days")
    return {"models": len(res["models"]), "out_of_sample": res["out_of_sample"]["main"],
            "in_sample": _mean([m["in_sample"] for m in res["models"]])}


def _mean(values) -> float | None:
    v = [x for x in values if x is not None]
    return round(sum(v) / len(v), 2) if v else None


class _Progress:
    """on_day for run_algorithm: write {"day", "done", "total"} to the run's row at most every PROGRESS_EVERY seconds, and on the last day."""

    def __init__(self, settings, run_id: str, report):
        self.settings, self.run_id, self.report = settings, run_id, report
        self.last = 0.0
        self.broken = False

    def __call__(self, done: int, total: int, day: date) -> None:
        now = time.monotonic()
        if self.broken or (done < total and now - self.last < PROGRESS_EVERY):
            return
        self.last = now
        from quantlab.core import db
        from quantlab.research import experiments as E
        try:
            with db.connect(self.settings.db_url()) as conn:
                E.record_progress(conn, self.run_id, {"day": day.isoformat(), "done": done, "total": total})
        except Exception as e:  # noqa: BLE001 -- progress is a nicety: stop writing it, never stop the backtest
            self.broken = True
            self.report(f"Could not write the progress ({type(e).__name__}: {e}); the backtest goes on")


def _record(settings, report, fn, *args) -> None:
    """Register in the database. If the database is unreachable, only warn; do not fail the backtest."""
    from quantlab.core import db
    try:
        with db.connect(settings.db_url()) as conn:
            fn(conn, *args)
    except Exception as e:  # noqa: BLE001
        report(f"Could not record the run in the database ({type(e).__name__}: {e}): the console's backtests page will not show it")


def recorded(settings, strategy: str | None = None, limit: int = 20, local: bool = False) -> tuple[list[dict], str]:
    """Past backtests, newest first: (rows, where they came from). ql admin backtest list, ql list (local=not SHARE).
    From the database when one is configured (everyone's backtests, as the site shows them); with none, when it can't be
    reached, or with local=True, from the run.json files in the local runs directory (this laptop's only)."""
    from quantlab.research import experiments as E
    if local:
        where = "this laptop"
    elif settings.database_url:
        from quantlab.core import db
        try:
            with db.connect(settings.db_url()) as conn:
                return E.find(conn, kind="backtest", name=strategy, limit=limit), "database"
        except Exception as e:  # noqa: BLE001 -- offline: fall back to this laptop's runs
            where = f"this laptop (the database could not be reached: {type(e).__name__})"
    else:
        where = "this laptop (no database configured)"
    return E.local_runs(settings.data_root, name=strategy, kind="backtest")[:limit], where


def one(settings, run_id: str) -> dict | None:
    """One backtest by run id, for ql admin backtest show: the database row (who ran it, the summary) merged over the local run.json
    (window, statistics, error) when this laptop has the run directory. None if neither knows it."""
    import json

    from quantlab.research import experiments as E
    row = None
    if settings.database_url:
        from quantlab.core import db
        try:
            with db.connect(settings.db_url()) as conn:
                row = E.get(conn, run_id)
        except Exception:  # noqa: BLE001 -- offline: the local run.json is enough
            row = None
    path = Path(settings.data_root) / "runs" / run_id / "run.json"
    local = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    if row is None and local is None:
        return None
    out = {**(local or {}), **{k: v for k, v in (row or {}).items() if v is not None}}
    if not out.get("statistics"):
        out["statistics"] = ((row or {}).get("summary") or {}).get("statistics") or {}
    out["run_dir"] = str(path.parent) if local is not None else None
    out["in_database"] = row is not None
    return out
