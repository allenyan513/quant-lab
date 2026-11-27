"""Command line: ql new, ql backtest, ql live.

    ql new <name> "<display name>" [--description ...] [--register-only]   register a strategy, generate strategies/<name>/ (registry.py)

    ql backtest <strategy> --start 2008-01-01 --end 2026-11-01 [--param k=v ...] [--evaluate 12]
    ql live <strategy> [--date 2026-11-19] [--param k=v ...]        single-day run, not published, results in the run directory

--evaluate calls evaluate_run of research.evaluate after the run.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from quantlab.data import calendar as cal
from quantlab.data.store import Store


def register(subparsers) -> None:
    n = subparsers.add_parser("new", help="create a strategy: register it in the database (listed in the console sidebar) and generate strategies/<name>/")
    n.add_argument("name", help="the strategy ID: starts with a lowercase letter, then only lowercase letters, digits and underscores, e.g. news_sentiment")
    n.add_argument("title", help="the display name in the console, e.g. \"News sentiment picks\"")
    n.add_argument("--description", default="", help="one sentence: how does this strategy make money?")
    n.add_argument("--register-only", action="store_true", help="strategies/<name>/ already exists; only register it")
    n.set_defaults(func=_new)

    b = subparsers.add_parser("backtest", help="backtest a QC-style strategy (a name under strategies/ or a folder)")
    b.add_argument("project", help="strategy: a name under strategies/, or a folder with a main.py")
    b.add_argument("--start", type=date.fromisoformat, help="first day (YYYY-MM-DD); defaults to the one set in the algorithm")
    b.add_argument("--end", type=date.fromisoformat, help="last day (YYYY-MM-DD); defaults to the one set in the algorithm")
    _common(b)
    b.add_argument("--evaluate", type=int, metavar="MONTHS", help="afterwards, evaluate the insights over this horizon in months (e.g. 12)")
    b.set_defaults(func=_backtest)

    v = subparsers.add_parser("live", help="run a single day (the daily production day) without publishing; results stay in the run directory")
    v.add_argument("project", help="strategy: a name under strategies/, or a folder with a main.py")
    v.add_argument("--date", type=date.fromisoformat, help="the day to run (YYYY-MM-DD); defaults to the next trading day that is due")
    _common(v)
    v.set_defaults(func=_live)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--param", action="append", default=[], metavar="k=v", help="algorithm parameter; may be given more than once")
    p.add_argument("--run-dir", type=Path, help="run directory; defaults to <data dir>/runs/<run_id>/")
    p.add_argument("--objects-dir", type=Path, help="shared object_store directory; defaults to <data dir>/objects/<strategy>/")
    p.add_argument("--data", type=Path, help="data directory; defaults to QUANTLAB_DATA")


def _params(items: list[str]) -> dict[str, str]:
    out = {}
    for it in items:
        if "=" not in it:
            raise SystemExit(f"--param must look like k=v: {it!r}")
        k, v = it.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _report(result) -> int:
    print(f"Run {result.run_id}: {result.status}")
    print(f"Directory: {result.run_dir}")
    for k, v in result.statistics.items():
        print(f"  {k}: {v}")
    if result.error:
        print(f"Error: {result.error}")
        log = Path(result.run_dir) / "log.txt"
        if log.is_file():
            tail = log.read_text(encoding="utf-8").splitlines()[-15:]
            print("Last lines of the log:")
            for line in tail:
                print(f"  {line}")
    return 0 if result.status == "completed" else 1


def _new(args, settings) -> int:
    from quantlab.core import db

    from . import registry
    registry.check_name(args.name)
    folder = registry.STRATEGIES / args.name
    if args.register_only and not (folder / "main.py").is_file():
        print(f"{folder} has no main.py: drop --register-only to generate it", file=sys.stderr)
        return 2
    if not args.register_only and folder.exists():
        print(f"{folder} already exists. To only register it, add --register-only", file=sys.stderr)
        return 2
    owner, email = registry.git_author()
    if settings.database_url is None:
        print("No database configured (QCLAB_DATABASE_URL), so the strategy cannot be registered. The repo's .env.dev already sets it: don't override it", file=sys.stderr)
        return 2
    with db.connect(settings.db_url()) as conn:
        row = registry.register(conn, args.name, args.title, args.description, owner, email)
    print(f"Registered: {row['title']} ({row['name']}), author {row['owner']}. It now shows in the sidebar of both the online and the local console")
    if not args.register_only:
        d = registry.scaffold(args.name, args.title, args.description, owner)
        print(f"Generated {d}: main.py (the four steps), README.md, config.json")
        print(f"Try a first run: uv run ql backtest {args.name} --start 2015-01-01")
    return 0


def _backtest(args, settings) -> int:
    """After the run: register in the database (experiments, kind = backtest; the console's backtest page reads it) and upload the run directory to the bucket (the console's detail page reads it).
    With no database configured, only the local run directory is written. With --run-dir given (not under the data directory's runs/), it is also neither registered nor uploaded."""
    from quantlab.research import experiments as E

    from .api import run_algorithm

    store = Store(args.data or settings.data_root)
    register = settings.database_url is not None and args.run_dir is None
    run_id = E.new_run_id()
    name = Path(args.project).name
    if register:
        params = {"start": args.start, "end": args.end, "params": _params(args.param), "evaluate": args.evaluate}
        _record(settings, E.record_start, {"run_id": run_id, "kind": "backtest", "name": name, "params": E._jsonable(params),
                                           "code_version": settings.code_version, "data_version": store.version,
                                           "where": "cloud" if settings.execution else "local", "status": "running",
                                           "execution": settings.execution})
    result = run_algorithm(args.project, store=store, start=args.start, end=args.end, params=_params(args.param),
                           run_dir=args.run_dir, objects_dir=args.objects_dir, run_id=run_id)
    code = _report(result)
    summary, error = None, result.error
    if args.evaluate and result.status == "completed":
        try:
            from quantlab.research.evaluate import evaluate_run
            summary = evaluate_run(result.run_dir, store, horizon=args.evaluate)
            print("Evaluation: " + ", ".join(f"{k} {v}" for k, v in summary.items() if k != "checks"))
        except (ImportError, ValueError) as e:
            print(f"Evaluation failed: {e}")
            error, code = f"Evaluation failed: {e}", 1
    if register:
        failed = result.status != "completed" or error
        # the backtest's statistics (annual return, Sharpe, max drawdown ...) and the engine fingerprint are saved too, and the equity curve goes into a separate table: the console's strategy page reads it directly (2026-11-26)
        from . import registry
        summary = {**(summary or {}), "statistics": dict(result.statistics), "engine": registry.engine_fingerprint()}
        _record(settings, E.record_finish, run_id, "failed" if failed else "completed", E._jsonable(summary),
                error or None)
        curve = registry.curve_of(result.run_dir)
        if curve is not None:
            _record(settings, registry.save_curve, run_id, curve)
        from quantlab.data import mirror
        try:
            mirror.upload(settings, result.run_dir)
        except Exception as e:  # noqa: BLE001 -- a failed upload only warns; the backtest itself is done
            print(f"Could not upload the run directory to the source of truth ({type(e).__name__}: {e}): the console's run page will not show its charts and log")
    return code


def _record(settings, fn, *args) -> None:
    """Register in the database. If the database is unreachable, only warn; do not fail the backtest."""
    from quantlab.core import db
    try:
        with db.connect(settings.db_url()) as conn:
            fn(conn, *args)
    except Exception as e:  # noqa: BLE001
        print(f"Could not record the run in the database ({type(e).__name__}: {e}): the console's backtests page will not show it")


def _live(args, settings) -> int:
    from .api import run_algorithm

    day = args.date or cal.grading_day()
    if not cal.is_session(day):
        print(f"{day} is not a trading day")
        return 1
    store = Store(args.data or settings.data_root)
    result = run_algorithm(args.project, store=store, start=day, end=day, params=_params(args.param), live_mode=True,
                           run_dir=args.run_dir, objects_dir=args.objects_dir)
    return _report(result)
