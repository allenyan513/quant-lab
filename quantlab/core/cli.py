"""ql store, ql fixtures, ql db: look at and manage the versions of the data directory, make fake data.

    ql store versions                 list the data versions
    ql store info                     rows and date range of each table
    ql store rollback <version>       point the current version back to an old one
    ql fixtures make <dir>            make a fake data directory with a few fake backtest directories
    ql fixtures seed [--days 30]      make fake pipeline run records in the database (only when job_runs is empty) and the
                                      daily result files of the live strategies for the last two days
    ql db status                      which migrations in sql/ the database (QCLAB_DATABASE_URL) has not run
    ql db migrate                     run them. The online database is migrated only this way, by Allen with .env.prod, before
                                      the release that needs it (QUANTLAB_ENV_FILE=.env.prod uv run ql db migrate); the service never migrates
"""
import sys
from pathlib import Path


def register(subparsers) -> None:
    store = subparsers.add_parser("store", help="Data directory versions").add_subparsers(dest="store_command", required=True)
    store.add_parser("versions", help="List data versions").set_defaults(func=_versions)
    store.add_parser("info", help="Rows and date range of each table").set_defaults(func=_info)
    rollback = store.add_parser("rollback", help="Point the current version back to an older one")
    rollback.add_argument("version")
    rollback.set_defaults(func=_rollback)

    dbp = subparsers.add_parser("db", help="Database migrations").add_subparsers(dest="db_command", required=True)
    dbp.add_parser("status", help="Migrations not run yet").set_defaults(func=_db_status)
    dbp.add_parser("migrate", help="Run the migrations not run yet").set_defaults(func=_db_migrate)
    fixtures = subparsers.add_parser("fixtures", help="Fake data").add_subparsers(dest="fixtures_command", required=True)
    make = fixtures.add_parser("make", help="Make a fake data directory")
    make.add_argument("root", type=Path)
    make.add_argument("--companies", type=int, default=80)
    make.set_defaults(func=_make)
    seed = fixtures.add_parser("seed", help="Seed the database with fake records")
    seed.add_argument("--days", type=int, default=30)
    seed.set_defaults(func=_seed)


def _where(url: str) -> str:
    """user@host/database, never the password."""
    from urllib.parse import urlsplit
    u = urlsplit(url)
    return f"{u.username or ''}@{u.hostname or 'local'}{u.path}"


def _db_status(args, settings) -> int:
    from quantlab.core import db
    url = settings.db_url()
    with db.connect(url) as conn:
        missing = db.pending(conn)
    print(f"{_where(url)}: " + (f"not run yet: {missing}" if missing else "all migrations have run"))
    return 0


def _db_migrate(args, settings) -> int:
    import psycopg

    from quantlab.core import db
    url = settings.db_url()
    try:
        applied = db.migrate(url)
    except psycopg.errors.InsufficientPrivilege as e:
        print(f"{_where(url)}: this account can't migrate ({e.diag.message_primary}). The online database needs the owner account: "
              "QUANTLAB_ENV_FILE=.env.prod uv run ql db migrate", file=sys.stderr)
        return 1
    print(f"{_where(url)}: " + (f"ran {applied}" if applied else "nothing to run"))
    return 0


def _versions(args, settings) -> int:
    from quantlab.data.store import Store
    for v in Store.versions(settings.data_root):
        print(f"{'*' if v['current'] else ' '} {v['version']}  {v['created_at'][:19]}  {v['note']}")
    return 0


def _info(args, settings) -> int:
    from quantlab.data.store import Store
    store = Store(settings.data_root)
    print(f"Data directory {store.root}, version {store.version}")
    for name in store.tables():
        i = store.info(name)
        span = f"{i['min_date']} .. {i['max_date']}" if i["min_date"] else ""
        print(f"  {name:<14} {i['rows']:>12,} rows  {i['files']:>3} files  {span}")
    return 0


def _rollback(args, settings) -> int:
    from quantlab.data.store import Store
    Store.rollback(settings.data_root, args.version)
    print(f"Current version now points back to {args.version}")
    return 0


def _make(args, settings) -> int:
    from quantlab.testing.fixtures import make_runs, make_store
    if (args.root / "CURRENT").exists():
        print(f"{args.root} is already a data directory; not overwriting", file=sys.stderr)
        return 1
    store = make_store(args.root, companies=args.companies)
    runs = make_runs(store)
    print(f"Fake data in {store.root} (version {store.version}), {len(runs)} fake backtest directories")
    return 0


def _seed(args, settings) -> int:
    from quantlab.core import db
    from quantlab.data.store import Store
    from quantlab.testing.seed import seed_database, seed_results
    if not (settings.data_root / "CURRENT").exists():
        print(f"{settings.data_root} is not a data directory: make one first with ql fixtures make", file=sys.stderr)
        return 1
    db.migrate(settings.db_url())
    store = Store(settings.data_root)
    written = seed_results(settings, store)
    with db.connect(settings.db_url()) as conn:
        out = seed_database(conn, store, days=args.days)
    print(f"Wrote {len(written)} result file(s); " + (f"created {out['runs']} run records over {len(out['days'])} days"
                                                    if out["runs"] else "the database already has run records, left it alone"))
    return 0
