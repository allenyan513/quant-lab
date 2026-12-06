"""ql data (pull, info, versions) and ql admin data (checks, reviews, cleanup, fake data).

    ql data pull [REMOTE] [--version V] [--tables ...] [--raw ...]
                                      pull a version of the remote to local; without REMOTE use the configured master
    ql data info                      the data on this laptop: version, the day it is updated to, each table, your own tables
    ql data versions [REMOTE] [--limit 20]
                                      the remote's versions, newest first, and which one this laptop has

    ql admin data check [--date D]    run the checks on the current data
    ql admin data blocked             whether the data update is stuck, where, and how to release it
                                      (reads the latest check in the database)
    ql admin data suspects --kind cap|price|split [--from D] [--to D]
                                      list suspect caps, prices not yet judged, or splits keeping a stock quarantined
    ql admin data review --kind cap|price|split --symbol S --from D [--to D] --verdict real|wrong --by NAME [--note T]
                                      record a verdict
    ql admin data gc [--keep-days 30] [--yes]
                                      clean up old versions (lists first, deletes only with --yes)
    ql admin data fake <dir> [--companies 80]
                                      make a fake data directory with a few fake backtests (was ql admin fixtures make)

Loading, updating and backfilling are not commands: the daily pipeline updates the data (quantlab/data/update.py), and
the first load, the backfill and adding delisted companies were one-off jobs (2026-11). To run one again, call
quantlab.data.load.load, quantlab.data.backfill.backfill or add_delisted from Python with QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env.
"""
import sys
from datetime import date
from pathlib import Path


def register(user, admin) -> None:
    user_data = user.add_parser("data", help="Data: pull it to this laptop, see what it has, the versions you can pull").add_subparsers(
        dest="data_command", required=True)
    data = admin.add_parser("data", help="Data store: check, review, clean up, fake data").add_subparsers(dest="data_command", required=True)
    check = data.add_parser("check", help="Run the checks on the current data")
    check.add_argument("--date", type=date.fromisoformat)
    check.set_defaults(func=_check)

    bl = data.add_parser("blocked", help="Whether the data update is blocked, where, and how to release it")
    bl.set_defaults(func=_blocked)
    sus = data.add_parser("suspects", help="Unreviewed suspect market caps and prices, or splits keeping a stock quarantined")
    sus.add_argument("--kind", choices=["cap", "price", "split"], required=True,
                     help="split: unreviewed splits the last split check flagged (needs the database)")
    sus.add_argument("--from", dest="first", type=date.fromisoformat)
    sus.add_argument("--to", dest="last", type=date.fromisoformat)
    sus.set_defaults(func=_suspects)
    rv = data.add_parser("review", help="Record a verdict (for one day or a range)")
    rv.add_argument("--kind", choices=["cap", "price", "split"], required=True, help="split: a mismatched split, --from is the split day")
    rv.add_argument("--symbol", required=True)
    rv.add_argument("--from", dest="first", type=date.fromisoformat, required=True)
    rv.add_argument("--to", dest="last", type=date.fromisoformat)
    rv.add_argument("--verdict", choices=["real", "wrong"], required=True)
    rv.add_argument("--by", required=True)
    rv.add_argument("--note", default="")
    rv.set_defaults(func=_review)
    pl = user_data.add_parser("pull", help="Pull a remote version to local")
    pl.add_argument("remote", nargs="?", help="gs://<bucket>[/<prefix>], the online service URL https://…, or a data directory; "
                    "default QUANTLAB_DATA_ORIGIN")
    pl.add_argument("--version", help="a version from ql data versions (default: the newest)")
    pl.add_argument("--tables", help="Only pull these tables, comma separated")
    pl.add_argument("--raw", action="store_true",
                    help="Also download the archived FMP / Ken French responses (raw/, ~850 MB in all on 2026-12-04)")
    pl.add_argument("--endpoint", help="With --raw: only these endpoints, comma separated (e.g. historical-price-eod)")
    pl.add_argument("--from", dest="first", type=date.fromisoformat, help="With --raw: archived on or after this day (UTC)")
    pl.add_argument("--to", dest="last", type=date.fromisoformat, help="With --raw: archived on or before this day (UTC)")
    pl.set_defaults(func=_pull)
    user_data.add_parser("info", help="The data on this laptop: its version, the day it is updated to, each table's rows and dates, "
                                      "and your own tables in data/mine/").set_defaults(func=_info)
    vs = user_data.add_parser("versions", help="The versions you can pull (newest first), and which one this laptop has")
    vs.add_argument("remote", nargs="?", help="as for ql data pull; default QUANTLAB_DATA_ORIGIN")
    vs.add_argument("--limit", type=int, default=20, help="how many of the newest versions to show (default 20)")
    vs.set_defaults(func=_versions)
    fake = data.add_parser("fake", help="Make a fake data directory (80 made-up companies, 2019-2024) with a few fake backtests")
    fake.add_argument("root", type=Path, metavar="<dir>")
    fake.add_argument("--companies", type=int, default=80)
    fake.set_defaults(func=_fake)
    g = data.add_parser("gc", help="Clean up old versions")
    g.add_argument("--keep-days", type=int, default=30)
    g.add_argument("--yes", action="store_true", help="Really delete (without it, only list)")
    g.set_defaults(func=_gc)


def _info(args, settings) -> int:
    """ql data info: what is on this laptop. It replaced ql admin store info, ql admin data status and ql admin data mine (2026-12-04)."""
    from quantlab.cli import console
    from quantlab.data import mine
    from quantlab.data.store import Store
    from quantlab.data.update import updated_through
    if not (Path(settings.data_root) / "CURRENT").exists():
        console.status(False, "No data on this laptop yet", console.rel(settings.data_root, folder=True))
        console.steps([("Pull it:", "uv run ql data pull")])
        return 1
    store = Store(settings.data_root)
    console.status(True, f"Data up to {updated_through(store) or '(empty)'}", f"version {store.version}")
    rows = []
    for name in store.tables():
        i = store.info(name)
        rows.append([name, f"{i['rows']:,}", str(i["files"]), str(i["min_date"] or "-"), str(i["max_date"] or "-")])
    console.table([("TABLE", "<"), ("ROWS", ">"), ("FILES", ">"), ("FROM", "<"), ("TO", "<")], rows)
    own = mine.names(settings.data_root)
    if own:
        print()
        console.table([("YOUR TABLE", "<"), ("ROWS", ">"), ("FROM", "<"), ("TO", "<"), ("COLUMNS", "<")],
                      [[o["name"], f"{o['rows']:,}", f"{o['first']:%Y-%m-%d}" if o["first"] is not None else "-",
                        f"{o['last']:%Y-%m-%d}" if o["last"] is not None else "-", ", ".join(o["columns"])] for o in own])
    console.fields([("Folder", console.rel(settings.data_root, folder=True)),
                    ("Your tables", console.rel(mine.folder(settings.data_root), folder=True),
                     "" if own else "(none yet: quantlab.data.mine.save, see quantlab/data/mine.py)")])
    return 0


def _versions(args, settings) -> int:
    """ql data versions: the remote's versions, so one can be pulled with --version (quantlab/data/sync.py versions())."""
    from quantlab.cli import console
    from quantlab.data import sync
    remote = args.remote or settings.data_origin
    if not remote:
        print("No remote: pass a REMOTE, or set QUANTLAB_DATA_ORIGIN in .env", file=sys.stderr)
        return 2
    here = Path(settings.data_root) / "CURRENT"
    here = here.read_text().strip() if here.exists() else None
    found = sync.versions(sync.remote_of(remote), limit=args.limit)
    rows = [[v["version"], v["created_at"][:16].replace("T", " "), " ".join(w for w in ("newest" if v["current"] else "",
             "here" if v["version"] == here else "") if w) or "", v["note"]] for v in found]
    console.table([("VERSION", "<"), ("MADE (UTC)", "<"), ("WHICH", "<"), ("NOTE", "<")], rows)
    if here and here not in {v["version"] for v in found}:
        console.fields([("This laptop", here, "(older than these, or not on the remote any more)")])
    console.steps([("Pull one:", "uv run ql data pull --version <version>")])
    return 0


def _check(args, settings) -> int:
    from quantlab.data.quality import blocking_failures, run_checks
    from quantlab.data.store import Store
    from quantlab.data.update import updated_through
    store = Store(settings.data_root)
    day = args.date or updated_through(store)
    if day is None:
        print("The data store is empty", file=sys.stderr)
        return 1
    reviews = None
    if settings.database_url:                       # a split or value a human already judged is not a failure
        from functools import partial

        from quantlab.core import db
        from quantlab.data.quality import DbReviews
        reviews = DbReviews(partial(db.connect, settings.database_url))
    else:
        print("(No database configured: splits and values already judged are counted as failures too)", file=sys.stderr)
    checks = run_checks(store, day, reviews=reviews)
    _print_checks(checks)
    return 1 if blocking_failures(checks) else 0


def _print_checks(checks) -> None:
    for c in checks:
        mark = "pass" if c.ok else ("FAIL" if c.level == "block" else "warn")
        print(f"  [{mark}] {c.name} ({'block' if c.level == 'block' else 'warn'}): {c.detail}")


def _split(text: str | None) -> list[str] | None:
    return [x.strip() for x in text.split(",") if x.strip()] if text else None


def _suspects(args, settings) -> int:
    from quantlab.data.quality import DbReviews, MemoryReviews, describe_suspects, suspects
    from quantlab.data.store import Store
    reviews = MemoryReviews()
    if settings.database_url:
        from functools import partial

        from quantlab.core import db
        reviews = DbReviews(partial(db.connect, settings.database_url))
    else:
        print("(No database configured, reviewed ones are listed too)", file=sys.stderr)
    if args.kind == "split":
        if not settings.database_url:
            print("Blocking splits are recorded in the database (data_checks); set QUANTLAB_DATABASE_URL", file=sys.stderr)
            return 1
        from quantlab.core import db
        from quantlab.data.quality import pending_splits
        with db.connect(settings.database_url) as conn:
            print(describe_suspects(pending_splits(conn, reviews), "split"))
        return 0
    s = suspects(Store(settings.data_root), args.kind, reviews, first=args.first, last=args.last)
    print(describe_suspects(s, args.kind))
    return 0


def _blocked(args, settings) -> int:
    from quantlab.core import db
    from quantlab.data.quality import blocked, describe_blocked
    if not settings.database_url:
        print("No database configured (QUANTLAB_DATABASE_URL)", file=sys.stderr)
        return 1
    from datetime import datetime

    from quantlab.core import NY
    from quantlab.jobs.schedule import describe_release, release_plan
    with db.connect(settings.database_url) as conn:
        b = blocked(conn)
        plan = None if b is None else release_plan(settings.data_root, datetime.now(NY))
    print(describe_blocked(b))
    if plan is not None:
        print(describe_release(plan, b["pending"], any(c["fix"] == "code" for c in b["checks"])))
    return 0 if b is None else 2


def _review(args, settings) -> int:
    from quantlab.core import db
    from quantlab.data.quality import set_verdict_range, sids_of
    from quantlab.data.store import Store
    if not settings.database_url:
        print("No database configured (QUANTLAB_DATABASE_URL)", file=sys.stderr)
        return 1
    sid = sids_of(Store(settings.data_root), [args.symbol]).get(args.symbol)
    if sid is None:
        print(f"Symbol not found: {args.symbol}", file=sys.stderr)
        return 1
    with db.connect(settings.database_url) as conn:
        n = set_verdict_range(conn, args.kind, sid, args.first, args.last or args.first, args.verdict, args.by, args.note)
    print(f"{args.symbol} (sid {sid}): recorded verdict {args.verdict} for {n} trading days")
    return 0


def _pull(args, settings) -> int:
    from quantlab.data import mirror
    from quantlab.data.sync import pull, pull_raw, remote_of
    remote = args.remote or settings.data_origin
    if not remote:
        print("No remote: pass a REMOTE, or set QUANTLAB_DATA_ORIGIN in .env", file=sys.stderr)
        return 2
    if not args.raw and (args.endpoint or args.first or args.last):
        print("--endpoint, --from and --to choose raw files: add --raw", file=sys.stderr)
        return 2
    src = remote_of(remote)
    report = pull(src, settings.data_root, args.version, _split(args.tables))
    # we pulled the master itself: remember it, so other files used later (models, run directories) are also downloaded
    # from it
    if remote == settings.data_origin:
        (Path(settings.data_root) / mirror.MARK).write_text(remote + "\n")
    print(f"Pulled version {report.version}: downloaded {report.downloaded:,} files ({report.bytes / 1e6:,.1f} MB), "
          f"{report.skipped:,} already local")
    if args.raw:
        raw = pull_raw(src, settings.data_root, _split(args.endpoint), args.first, args.last)
        print(f"Raw: downloaded {raw.downloaded:,} files ({raw.bytes / 1e6:,.1f} MB), {raw.skipped:,} already local, "
              f"under {Path(settings.data_root) / 'raw'}")
    return 0


def _fake(args, settings) -> int:
    from quantlab.testing.fixtures import make_runs, make_store
    if (args.root / "CURRENT").exists():
        print(f"{args.root} is already a data directory; not overwriting", file=sys.stderr)
        return 1
    store = make_store(args.root, companies=args.companies)
    runs = make_runs(store)
    print(f"Fake data in {store.root} (version {store.version}), {len(runs)} fake backtest directories")
    return 0


def _gc(args, settings) -> int:
    from quantlab.data.sync import gc
    report = gc(settings.data_root, keep_days=args.keep_days, yes=args.yes)
    print(f"Keeping {len(report.keep)} versions; {'deleted' if report.deleted else 'would delete'} {len(report.drop_manifests)} versions, "
          f"{len(report.drop_files):,} data files ({report.bytes / 1e6:,.1f} MB)")
    for rel in report.drop_files[:20]:
        print(f"  {rel}")
    if not report.deleted and (report.drop_files or report.drop_manifests):
        print("Add --yes to really delete")
    return 0
