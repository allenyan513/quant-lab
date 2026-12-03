"""Command line: ql new, ql backtest run/list/show, ql admin live.

    ql new <name> [--description ...]                    generate strategies/<name>/ (registry.py): the site lists the folder

    ql backtest run <strategy> [--param k=v ...] [--evaluate 12]
    ql backtest list [strategy] [--limit 20]            past backtests, newest first (the database; with none, this laptop's runs)
    ql backtest show <run_id>                            one backtest: what was run, its statistics, where its files are
    ql admin live <strategy> [--date 2026-11-19] [--param k=v ...]  single-day run, not published, results in the run directory

The backtest window lives only in the strategy's code (set_start_date / set_end_date; no end date = to the last day of data),
so there is one place to read and change it (2026-11-30: --start / --end were dropped, they silently overrode the code).
--evaluate calls evaluate_run of research.evaluate after the run.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from quantlab.core import console
from quantlab.data import calendar as cal
from quantlab.data.store import Store


def register(user, admin) -> None:
    n = user.add_parser("new", help="create a strategy: generate strategies/<name>/ (the site lists the folders in its code)")
    n.add_argument("name", help="the strategy's name, shown everywhere: starts with a lowercase letter, then only lowercase letters, digits and "
                                "underscores, e.g. news_sentiment")
    n.add_argument("--description", default="", help="one sentence: how does this strategy make money?")
    n.set_defaults(func=_new)

    bt = user.add_parser("backtest", help="backtests: run one, list them, show one").add_subparsers(dest="backtest_command", required=True)
    b = bt.add_parser("run", help="backtest a QC-style strategy (a name under strategies/ or a folder) over the dates set in its code")
    b.add_argument("project", help="strategy: a name under strategies/, or a folder with a main.py")
    for gone in ("--start", "--end"):                 # dropped 2026-11-30: caught only to say where the dates went
        b.add_argument(gone, help=argparse.SUPPRESS)
    _common(b)
    b.add_argument("--evaluate", type=int, metavar="MONTHS", help="afterwards, evaluate the insights over this horizon in months (e.g. 12)")
    b.set_defaults(func=_backtest)
    ls = bt.add_parser("list", help="past backtests, newest first (everyone's, from the database; with none, this laptop's)")
    ls.add_argument("strategy", nargs="?", help="only this strategy's")
    ls.add_argument("--limit", type=int, default=20)
    ls.set_defaults(func=_list)
    sh = bt.add_parser("show", help="one backtest: what was run, its statistics, where its files are")
    sh.add_argument("run_id", help="the run id, as ql backtest list prints it")
    sh.set_defaults(func=_show)

    v = admin.add_parser("live", help="run a single day (the daily production day) without publishing; results stay in the run directory")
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


def _report(result, kind: str, link: str | None = None) -> int:
    """Status line, the statistics, on failure the error and the last lines of the log, and last where to find the run
    (quantlab/core/console.py: where things are always comes last, right above the prompt)."""
    ok = result.status == "completed"
    console.status(ok, f"{kind} {result.status}", result.run_id)
    console.fields(list(result.statistics.items()), right=True)
    if result.error:
        console.fields([("Error", result.error)])
        log = Path(result.run_dir) / "log.txt"
        if log.is_file():
            console.lines("Last lines of the log", log.read_text(encoding="utf-8").splitlines()[-15:])
    console.fields([("Folder", console.rel(result.run_dir, folder=True)),
                    ("Dashboard", link, "(needs ./scripts/dev.sh running)")])
    return 0 if ok else 1


def _new(args, settings) -> int:
    from quantlab.engine import registry
    registry.check_name(args.name)
    folder = registry.STRATEGIES / args.name
    if folder.exists():
        print(f"{folder} already exists: pick another name", file=sys.stderr)
        return 2
    owner, email = registry.git_author()
    d = registry.scaffold(args.name, args.description.strip(), owner, owner_email=email)
    console.status(True, f"Created strategy {args.name}")
    console.fields([("Files", "main.py  research.ipynb  README.md  config.json"), ("Author", owner)])
    console.steps([("Try the idea in", console.rel(d / "research.ipynb")),
                   ("Write it in", console.rel(d / "main.py")),
                   ("Run a backtest:", f"uv run ql backtest run {args.name}")])
    console.fields([("Folder", console.rel(d, folder=True)),                      # where things are: last
                    ("Dashboard", f"{settings.dashboard_url}/strategy/{args.name}", "(needs ./scripts/dev.sh running)")])
    return 0


def _backtest(args, settings) -> int:
    """Run, then register in the database and upload the run directory (quantlab/engine/backtest.py). With no database configured, only the
    local run directory is written. With --run-dir given (not under the data directory's runs/), it is also neither registered nor uploaded."""
    from quantlab.engine.backtest import run_and_record
    from quantlab.engine.registry import git_author

    if args.start or args.end:
        console.status(False, "--start and --end are gone: the dates live in the strategy's code")
        console.fields([("Change", "set_start_date(...) / set_end_date(...) in initialize() of main.py"),
                        ("Then run", f"uv run ql backtest run {args.project}")])
        return 2
    store = Store(args.data or settings.data_root)
    try:
        name, email = git_author()
        who = email or name                          # the site shows who ran it ("Started by me" matches the sign-in email)
    except Exception:  # noqa: BLE001 -- no git name: the run just has no author
        who = None
    bar = console.Progress("Backtest")              # on stderr, only on a terminal; cleared before any other line

    def report(message: str) -> None:
        bar.clear()
        print(message)

    try:
        result, code = run_and_record(settings, args.project, store=store, start=None, end=None, params=_params(args.param),
                                      register=args.run_dir is None, run_dir=args.run_dir, objects_dir=args.objects_dir,
                                      evaluate=args.evaluate, requested_by=who, report=report, on_day=bar)
    finally:
        bar.clear()
    registered = args.run_dir is None and settings.database_url is not None     # the same test as run_and_record: only those reach the site
    link = f"{settings.dashboard_url}/strategy/{Path(args.project).name}/backtests/{result.run_id}" if registered else None
    return max(code, _report(result, "Backtest", link))


def _list(args, settings) -> int:
    from quantlab.engine.backtest import recorded
    rows, where = recorded(settings, args.strategy, args.limit)
    if not rows:
        console.status(True, "No backtests yet", f"({where})")
        console.steps([("Run one:", "uv run ql backtest run <strategy>")])
        return 0
    print(f"Backtests, newest first ({where})")
    for r in rows:
        stats = (r.get("summary") or {}).get("statistics") or r.get("statistics") or {}
        started = str(r.get("started_at") or "")[:16].replace("T", " ")
        print(f"  {r['run_id']}  {r['name']:<20} {r['status']:<9} {started:<16}  "
              f"annual {stats.get('Annual Return', '-'):>8}  sharpe {stats.get('Sharpe Ratio', '-'):>6}  {r.get('requested_by') or ''}")
    console.steps([("Details of one:", "uv run ql backtest show <run_id>")])
    return 0


def _show(args, settings) -> int:
    from quantlab.engine.backtest import one
    r = one(settings, args.run_id)
    if r is None:
        console.status(False, f"No backtest {args.run_id}", "(not in the database, nor in this laptop's runs directory)")
        return 1
    ok = r.get("status") == "completed"
    console.status(ok, f"Backtest {r.get('name')} {r.get('status')}", r["run_id"])
    window = f"{r['start']} .. {r['end']}" if r.get("start") else None
    params = r.get("params") or {}
    params = params.get("params", params) if isinstance(params.get("params"), dict) else params   # the database keeps them nested
    console.fields([("Started", str(r.get("started_at") or "")[:19].replace("T", " ")), ("By", r.get("requested_by")),
                    ("Window", window), ("Parameters", ", ".join(f"{k}={v}" for k, v in params.items())),
                    ("Code", r.get("code_version")), ("Data", r.get("data_version"))])
    console.fields(list((r.get("statistics") or {}).items()), right=True)
    if r.get("error"):
        console.fields([("Error", r["error"])])
    link = f"{settings.dashboard_url}/strategy/{r.get('name')}/backtests/{r['run_id']}" if r["in_database"] else None
    console.fields([("Folder", console.rel(r["run_dir"], folder=True) if r.get("run_dir") else None),
                    ("Dashboard", link, "(needs ./scripts/dev.sh running)")])
    return 0


def _live(args, settings) -> int:
    from quantlab.engine.api import run_algorithm

    day = args.date or cal.grading_day()
    if not cal.is_session(day):
        console.status(False, f"{day} is not a trading day")
        return 1
    store = Store(args.data or settings.data_root)
    result = run_algorithm(args.project, store=store, start=day, end=day, params=_params(args.param), live_mode=True,
                           run_dir=args.run_dir, objects_dir=args.objects_dir)
    return _report(result, "Live day")
