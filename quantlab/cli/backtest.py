"""ql backtest and ql admin backtest: run a strategy's main.py over history, and look up past backtests.

    ql backtest <name> [--param k=v ...] [--evaluate 12] backtest it: statistics here, the full report in report.html
    ql admin backtest list [name] [--limit 20]           past backtests, newest first (the database; with none, this laptop's runs)
    ql admin backtest show <run_id>                      one backtest: what was run, its statistics, where its files are

The backtest window lives only in the strategy's code (set_start_date / set_end_date; no end date = to the last day of data),
so there is one place to read and change it (2026-11-30: --start / --end were dropped, they silently overrode the code).
--evaluate calls evaluate_run of research.evaluate after the run.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from quantlab.cli import console
from quantlab.cli.common import parse_params, report_run, run_options, strategy_name
from quantlab.data.store import Store


def register(user, admin) -> None:
    b = user.add_parser("backtest", help="backtest a strategy over the dates in its main.py: statistics here, the full report in report.html",
                        epilog="examples:\n  uv run ql backtest momentum_top20\n  uv run ql backtest momentum_top20 --param top=30",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    b.add_argument("project", metavar="<name>", help="a strategy under strategies/ (or a folder with a main.py)")
    for gone in ("--start", "--end"):                 # dropped 2026-11-30: caught only to say where the dates went
        b.add_argument(gone, help=argparse.SUPPRESS)
    run_options(b)
    b.add_argument("--evaluate", type=int, metavar="MONTHS", help="afterwards, evaluate the insights over this horizon in months (e.g. 12)")
    b.set_defaults(func=_backtest)

    bt = admin.add_parser("backtest", help="past backtests: list them, show one").add_subparsers(dest="backtest_command", required=True)
    ls = bt.add_parser("list", help="past backtests, newest first (everyone's, from the database; with none, this laptop's)")
    ls.add_argument("strategy", nargs="?", help="only this strategy's")
    ls.add_argument("--limit", type=int, default=20)
    ls.set_defaults(func=_list)
    sh = bt.add_parser("show", help="one backtest: what was run, its statistics, where its files are")
    sh.add_argument("run_id", help="the run id, as ql admin backtest list prints it")
    sh.set_defaults(func=_show)


def _backtest(args, settings) -> int:
    """Run and write the local run directory with report.html (quantlab/engine/backtest.py). Sharing (register in the database, upload
    the run directory, the dashboard link) is off for now: backtest.SHARE. With it on, --run-dir still keeps a run local."""
    from quantlab.engine import backtest
    from quantlab.engine.registry import git_author

    if args.start or args.end:
        console.status(False, "--start and --end are gone: the dates live in the strategy's code")
        console.fields([("Change", "set_start_date(...) / set_end_date(...) in initialize() of main.py"),
                        ("Then run", f"uv run ql backtest {args.project}")])
        return 2
    args.project = strategy_name(args.project)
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
        share = backtest.SHARE and args.run_dir is None    # off for now: local only (backtest.SHARE)
        result, code = backtest.run_and_record(settings, args.project, store=store, start=None, end=None,
                                               params=parse_params(args.param), register=share, run_dir=args.run_dir,
                                               objects_dir=args.objects_dir, evaluate=args.evaluate, requested_by=who,
                                               report=report, on_day=bar)
    finally:
        bar.clear()
    registered = share and settings.database_url is not None     # the same test as run_and_record: only those reach the site
    link = f"{settings.dashboard_url}/strategy/{Path(args.project).name}/backtests/{result.run_id}" if registered else None
    return max(code, report_run(result, "Backtest", link))


def _list(args, settings) -> int:
    from quantlab.engine.backtest import SHARE, recorded
    rows, where = recorded(settings, args.strategy, args.limit, local=not SHARE)
    if not rows:
        console.status(True, "No backtests yet", f"({where})")
        console.steps([("Run one:", "uv run ql backtest <name>")])
        return 0
    print(f"Backtests, newest first ({where})")
    for r in rows:
        stats = (r.get("summary") or {}).get("statistics") or r.get("statistics") or {}
        started = str(r.get("started_at") or "")[:16].replace("T", " ")
        print(f"  {r['run_id']}  {r['name']:<20} {r['status']:<9} {started:<16}  "
              f"annual {stats.get('Annual Return', '-'):>8}  sharpe {stats.get('Sharpe Ratio', '-'):>6}  {r.get('requested_by') or ''}")
    console.steps([("Details of one:", "uv run ql admin backtest show <run_id>")])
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


