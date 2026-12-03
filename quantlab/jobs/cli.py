"""The command line of the jobs. Two entry points use the same arguments and handlers:

    python -m quantlab.jobs <job> ...     command-line entry
    ql admin job <job> ...                run manually on this machine
    In the cloud the command line is not used: the service's /tasks/... endpoints call the same functions (quantlab/jobs/http.py)

    daily [--as-of YYYY-MM-DD]
        The daily pipeline. With no arguments: the next trading day (this is what the schedule triggers). --as-of: rerun a past day.
        Prints one line of JSON at the end (jobs.daily.outcome). Exit code: 1 if a step failed (a strategy's results included),
        0 otherwise (including "FMP is not complete yet" and "the previous run is still going").
    watchdog
        Deadline check: alert for every live strategy without results/<id>/<next trading day>.json. Exit code 1 when there is a problem.
    start daily [--as-of YYYY-MM-DD] | start watchdog
        Not run here: ask the online service to run it (POST <QCLAB_API_URL>/tasks/daily/start or /tasks/watchdog, with QCLAB_API_TOKEN), the same
        requests Cloud Scheduler sends. For reruns and backfills: QUANTLAB_ENV_FILE=.env.prod uv run ql admin job start daily --as-of 2026-11-30
    rollback <version>
        Point the data's CURRENT back to an old version (when there is a source of truth, it changes that one), holding the pipeline lock: no rollback while the pipeline is running.
"""
import sys
from datetime import date


def register(user, admin) -> None:
    job = admin.add_parser("job", help="Daily pipeline and deadline check (same code as the cloud jobs)")
    add_commands(job.add_subparsers(dest="job_command", required=True))


def add_commands(sub) -> None:
    daily = sub.add_parser("daily", help="Daily pipeline: update data -> checks -> features -> each live strategy's result file")
    daily.add_argument("--as-of", type=date.fromisoformat, help="Grading day (default: the next trading day)")
    daily.set_defaults(func=run_daily)
    sub.add_parser("watchdog", help="Deadline check: alert when a live strategy has no result file for the next trading day").set_defaults(func=run_watchdog)
    start = sub.add_parser("start", help="Ask the online service to run a task (reruns, backfills): needs QCLAB_API_TOKEN, e.g. QUANTLAB_ENV_FILE=.env.prod")
    start.add_argument("task", choices=("daily", "watchdog"))
    start.add_argument("--as-of", type=date.fromisoformat, help="daily only: the grading day (default: the next trading day)")
    start.set_defaults(func=run_start)
    rollback = sub.add_parser("rollback", help="Point the data directory back to an older version (holds the pipeline lock)")
    rollback.add_argument("version")
    rollback.set_defaults(func=run_rollback)


def run_daily(args, settings, deps=None) -> int:
    from .daily import run
    deps = deps or _real(settings)
    try:
        outcome = run(deps, as_of=args.as_of)
    except ValueError as e:                     # bad argument: e.g. --as-of is not a trading day
        print(f"Bad arguments: {e}", file=sys.stderr)
        return 2
    print(outcome.to_json(), flush=True)
    return outcome.exit_code()


def run_watchdog(args, settings, deps=None) -> int:
    from .watchdog import check
    deps = deps or _real(settings)
    return 1 if check(deps) else 0


def run_start(args, settings, post=None) -> int:
    """POST <QCLAB_API_URL>/tasks/daily/start (returns at once; the run goes on in the service) or /tasks/watchdog (waits, a few seconds).
    The same requests Cloud Scheduler sends (scripts/scheduler.sh). Follow a daily run in the console's Daily runs page."""
    import json

    import httpx
    if not settings.api_token:
        print("No QCLAB_API_TOKEN: run with the owner's file, e.g. QUANTLAB_ENV_FILE=.env.prod uv run ql admin job start daily", file=sys.stderr)
        return 2
    path = "/tasks/daily/start" if args.task == "daily" else "/tasks/watchdog"
    params = {"as_of": args.as_of.isoformat()} if args.task == "daily" and args.as_of else None
    r = (post or httpx.post)(f"{settings.api_url}{path}", params=params, headers={"Authorization": f"Bearer {settings.api_token}"},
                             timeout=120)
    try:
        body = r.json()
    except ValueError:
        body = r.text[:500]
    print(f"{settings.api_url}{path}: HTTP {r.status_code}\n{json.dumps(body, ensure_ascii=False, indent=1, default=str)}")
    bad = r.status_code >= 400 or (isinstance(body, dict) and (body.get("problems") or body.get("alerts")))
    return 1 if bad else 0


def _real(settings):
    """The real steps. The database is not migrated here: migrations are run by hand (ql admin db migrate)."""
    from .steps import real_deps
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


