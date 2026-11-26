"""The command line of the jobs. Two entry points use the same arguments and handlers:

    python -m quantlab.jobs <job> ...     command-line entry
    ql job <job> ...                      run manually on this machine
    In the cloud the command line is not used: the service's /tasks/... endpoints call the same functions (quantlab/jobs/http.py)

    daily [--as-of YYYY-MM-DD] [--product grades] [--models v4,v5] [--test] [--force]
        The daily pipeline. With no arguments: rate the next trading day (this is what the schedule triggers). --as-of: rerun a past day.
        Prints one line of JSON at the end (jobs.daily.outcome). Exit code: 1 if the current version failed, 0 otherwise (including "FMP is not complete yet" and "the previous run is still going").
    watchdog
        Deadline check: alert if the current version of the next trading day is still unpublished. Exit code 1 when there is a problem.
    rollback <version>
        Point the data's CURRENT back to an old version (when there is a source of truth, it changes that one), holding the pipeline lock: no rollback while the pipeline is running.
"""
import sys
from datetime import date


def register(subparsers) -> None:
    job = subparsers.add_parser("job", help="Daily pipeline and deadline check (same code as the cloud jobs)")
    add_commands(job.add_subparsers(dest="job_command", required=True))


def add_commands(sub) -> None:
    daily = sub.add_parser("daily", help="Daily pipeline: update data -> features -> grades -> publish")
    daily.add_argument("--as-of", type=date.fromisoformat, help="Grading day (default: the next trading day)")
    daily.add_argument("--product", default="grades", help="Products, comma-separated (default: grades)")
    daily.add_argument("--models", help="Only run these versions, comma-separated (default: the current version for the day; others need --test)")
    daily.add_argument("--test", action="store_true", help="Run in the test role: version gets a -test suffix and stays out of the website's pull list")
    daily.add_argument("--force", action="store_true", help="Rerun models that failed (published ones still never change)")
    daily.set_defaults(func=run_daily)
    sub.add_parser("watchdog", help="Deadline check: alert when something due is not published").set_defaults(func=run_watchdog)
    rollback = sub.add_parser("rollback", help="Point the data directory back to an older version (holds the pipeline lock)")
    rollback.add_argument("version")
    rollback.set_defaults(func=run_rollback)


def _split(text):
    return [x.strip() for x in text.split(",") if x.strip()] if text else None


def run_daily(args, settings, deps=None) -> int:
    from .daily import run
    deps = deps or _real(settings)
    try:
        outcome = run(deps, as_of=args.as_of, products=_split(args.product) or ["grades"], models=_split(args.models),
                      test=args.test, force=args.force)
    except ValueError as e:                     # bad argument: e.g. --as-of is not a trading day
        print(f"Bad arguments: {e}", file=sys.stderr)
        return 2
    print(outcome.to_json(), flush=True)
    return outcome.exit_code()


def run_watchdog(args, settings, deps=None) -> int:
    from quantlab.sweetvaluelab.watchdog import check
    deps = deps or _real(settings)
    return 1 if check(deps) else 0


def _real(settings):
    """The real thing: first migrate the database to the latest (done at service and job startup; locked, so only one really runs), then assemble the steps."""
    from quantlab.core import db

    from .steps import real_deps
    db.migrate(settings.db_url())
    return real_deps(settings)


def run_rollback(args, settings, connect=None) -> int:
    from functools import partial

    from quantlab.contracts.errors import QuantLabError
    from quantlab.core import db
    from quantlab.data import mirror
    from quantlab.data.store import Store

    from .daily import PIPELINE_LOCK
    connect = connect or partial(db.connect, settings.db_url())
    if mirror.enabled(settings):                     # there is a source of truth: change the CURRENT of the source of truth
        try:
            mirror.rollback(settings, args.version, connect)
        except QuantLabError as e:
            print(str(e), file=sys.stderr)
            return 1
    else:
        with connect() as conn, db.advisory_lock(conn, PIPELINE_LOCK) as got:
            if not got:
                print("The pipeline is running (lock held); roll back after it finishes", file=sys.stderr)
                return 1
            Store.rollback(settings.data_root, args.version)
    print(f"Data directory {settings.data_root} now points back to version {args.version}", flush=True)
    return 0


