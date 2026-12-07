"""One backtest, run on this laptop: what `ql backtest` does.

    run_and_record(settings, project, store=..., start=None, end=None) -> (RunResult, exit code)

Steps: run_algorithm -> (models trained inside the strategy: in-sample against out-of-sample, research/evaluate.py
evaluate_training) -> report.html in the run directory (engine/report.py, opens offline). Only the local run directory is
written: nothing goes to the database or the bucket (sharing backtests was removed on 2026-12-07).
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from quantlab.data.store import Store


def run_and_record(settings, project: str | Path, *, store: Store, start: date | None, end: date | None,
                   params: dict[str, str] | None = None, run_id: str | None = None,
                   run_dir: Path | None = None, objects_dir: Path | None = None, evaluate: int | None = None,
                   report=print, on_day=None):
    """Returns (RunResult, exit code: 0 completed, 1 failed). Called by ql backtest; the window comes from the
    strategy's code (start / end stay None). report: where the warnings go.
    on_day(done, total, day): called after each trading day (ql backtest's progress bar)."""
    from quantlab.research import experiments as E  # lazy: loads psycopg

    from .api import run_algorithm  # lazy: loads pandas

    run_id = run_id or E.new_run_id()
    params = dict(params or {})
    result = run_algorithm(project, store=store, start=start, end=end, params=params, run_dir=run_dir,
                           objects_dir=objects_dir, run_id=run_id, on_day=on_day, where="local")
    code = 0 if result.status == "completed" else 1
    if evaluate and result.status == "completed":
        try:
            from quantlab.research.evaluate import evaluate_run  # lazy: loads pandas
            summary = evaluate_run(result.run_dir, store, horizon=evaluate)
            report("Evaluation: " + ", ".join(f"{k} {v}" for k, v in summary.items() if k != "checks"))
        except (ImportError, ValueError) as e:
            report(f"Evaluation failed: {e}")
            code = 1
    if result.status == "completed":
        _evaluate_training(result, store, project, report)
    try:
        from .report import write as write_report  # lazy: inside the try: a broken report never fails the backtest
        write_report(result.run_dir)
    except Exception as e:  # noqa: BLE001 -- the report is a view of the run: never fail the backtest over it
        report(f"Could not write report.html ({type(e).__name__}: {e})")
    return result, code


def _evaluate_training(result, store: Store, project, report) -> None:
    """A run that trained models inside the strategy (run.json "training"): each model's in-sample against out-of-sample
    (research/evaluate.py evaluate_training), printed as a table. Failing only warns: the backtest itself is done."""
    run = json.loads((Path(result.run_dir) / "run.json").read_text(encoding="utf-8"))
    if not run.get("training"):
        return
    try:
        from quantlab.research.evaluate import evaluate_training  # lazy: loads pandas
        res = evaluate_training(result.run_dir, store, project=project)
    except Exception as e:  # noqa: BLE001
        report(f"Could not compare the trained models in and out of sample ({type(e).__name__}: {e})")
        return
    fmt = lambda v: "-" if v is None else f"{v:+.2f}"  # noqa: E731
    report("Trained models: in sample (the rows it learned from) against out of sample (the days it then scored), "
           "top 10% beating the median stock, pp")
    for m in res["models"]:
        note = f"  ({m['note']})" if m["note"] else ""
        report(f"  {m['trained_on']}  learned {m['first']} to {m['last']}  in {fmt(m['in_sample'])}  "
               f"out {fmt(m['out_of_sample'])}{note}")
    report(f"  all days out of sample: {fmt(res['out_of_sample']['main'])} over {res['out_of_sample']['days']} days")


def recorded(settings, strategy: str | None = None, limit: int = 20) -> list[dict]:
    """Past backtests on this laptop, newest first: the run.json files in the local runs directory. ql admin backtest list, ql list."""
    from quantlab.research import experiments as E  # lazy: loads psycopg
    return E.local_runs(settings.data_root, name=strategy, kind="backtest")[:limit]


def one(settings, run_id: str) -> dict | None:
    """One backtest by run id, for ql admin backtest show: its local run.json, with where its folder is. None if this laptop
    doesn't have it."""
    path = Path(settings.data_root) / "runs" / run_id / "run.json"
    if not path.is_file():
        return None
    out = json.loads(path.read_text(encoding="utf-8"))
    out.setdefault("statistics", {})
    out["run_dir"] = str(path.parent)
    return out
