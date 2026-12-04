"""ql admin fixtures: fake data, for the local site and for trying commands without the real data.

    ql admin fixtures make <dir>      make a fake data directory with a few fake backtest directories
    ql admin fixtures seed [--days 30]
                                      make fake pipeline run records in the database (only when job_runs is empty) and the
                                      daily result files of the live strategies for the last two days
"""
import sys
from pathlib import Path


def register(user, admin) -> None:
    fixtures = admin.add_parser("fixtures", help="Fake data").add_subparsers(dest="fixtures_command", required=True)
    make = fixtures.add_parser("make", help="Make a fake data directory")
    make.add_argument("root", type=Path)
    make.add_argument("--companies", type=int, default=80)
    make.set_defaults(func=_make)
    seed = fixtures.add_parser("seed", help="Seed the database with fake records")
    seed.add_argument("--days", type=int, default=30)
    seed.set_defaults(func=_seed)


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
        print(f"{settings.data_root} is not a data directory: make one first with ql admin fixtures make", file=sys.stderr)
        return 1
    db.migrate(settings.db_url())
    store = Store(settings.data_root)
    written = seed_results(settings, store)
    with db.connect(settings.db_url()) as conn:
        out = seed_database(conn, store, days=args.days)
    print(f"Wrote {len(written)} result file(s); " + (f"created {out['runs']} run records over {len(out['days'])} days"
                                                    if out["runs"] else "the database already has run records, left it alone"))
    return 0
