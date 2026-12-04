"""ql data pull and ql admin data (status, (load, daily update, checks, reviews, catalog, your own tables).

    ql admin data load [--years 3 | --from D] [--to D] [--symbols A,B] [--batch 200]
                                      first load or backfill a stretch of history
    ql admin data update [--date D] [--no-discover]
                                      bring data up to the close of D (default: last closed trading day)
    ql admin data status              which day the data is updated to, how many rows in each table
    ql admin data check [--date D]    run the checks on the current data
    ql admin data blocked             whether the data update is stuck, where, and how to release it
                                      (reads the latest check in the database)
    ql admin data backfill --from D [--tables ...] [--budget-gb G]
                                      fill in history before the load start (resumable after an interruption)
    ql admin data suspects --kind cap|price|split [--from D] [--to D]
                                      list suspect caps, prices not yet judged, or splits keeping a stock quarantined
    ql admin data review --kind cap|price|split --symbol S --from D [--to D] --verdict real|wrong --by NAME [--note T]
                                      record a verdict
    ql data pull [REMOTE] [--version V] [--tables ...]
                                      pull a version of the remote to local; without REMOTE use the configured master
    ql admin data gc [--keep-days 30] [--yes]
                                      clean up old versions (lists first, deletes only with --yes)
    ql admin data mine                list the tables you put in data/mine/ yourself (quantlab/data/mine.py)
    ql admin data add-delisted [--from D] [--budget-gb G]
                                      add companies on the three US exchanges from FMP's delisted list
    ql admin data catalog [--write FILE]
                                      description of the data directory: each table's range, number of securities per
                                      year, known biases
    ql admin data french              fetch the Fama-French factors (the first run backfills the table)
"""
import sys
from datetime import date
from pathlib import Path

from quantlab.core.errors import DataCheckFailed, DataNotReady


def register(user, admin) -> None:
    user_data = user.add_parser("data", help="Data: pull it to this laptop").add_subparsers(
        dest="data_command", required=True)
    data = admin.add_parser("data", help="Data store: load, update, check, review, catalog").add_subparsers(dest="data_command", required=True)
    load = data.add_parser("load", help="First load, or load a span of history")
    load.add_argument("--years", type=int, default=3, help="How many years back to load (default 3)")
    load.add_argument("--from", dest="first", type=date.fromisoformat, help="Start date (overrides --years)")
    load.add_argument("--to", dest="last", type=date.fromisoformat, help="End date (default: the last trading day that has closed)")
    load.add_argument("--symbols", help="Only load these symbols, comma separated (FMP spelling). For trial runs")
    load.add_argument("--batch", type=int, default=200)
    load.set_defaults(func=_load)
    update = data.add_parser("update", help="Update the data to the close of a trading day")
    update.add_argument("--date", type=date.fromisoformat)
    update.add_argument("--no-discover", action="store_true", help="Skip the market-wide symbol list, only update known securities (for test stores)")
    update.set_defaults(func=_update)
    data.add_parser("status", help="How far the data is updated").set_defaults(func=_status)
    data.add_parser("french", help="Fetch Fama-French factors once (Ken French library; the first run backfills the table)").set_defaults(
        func=_french)
    check = data.add_parser("check", help="Run the checks on the current data")
    check.add_argument("--date", type=date.fromisoformat)
    check.set_defaults(func=_check)

    bf = data.add_parser("backfill", help="Backfill history before the load start")
    bf.add_argument("--from", dest="first", type=date.fromisoformat, default=date(2006, 1, 1))
    bf.add_argument("--tables", help="Comma separated: prices,actions,caps,statements,annual,earnings,ratings,sectors,fx (default all)")
    bf.add_argument("--budget-gb", type=float, help="Max GB of traffic for this run; stops when reached (the next run continues)")
    bf.add_argument("--symbols", help="Only these symbols, comma separated. For trial runs")
    bf.add_argument("--batch", type=int, default=200)
    bf.set_defaults(func=_backfill)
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
    pl.add_argument("--version")
    pl.add_argument("--tables", help="Only pull these tables, comma separated")
    pl.add_argument("--raw", action="store_true",
                    help="Also download the archived FMP / Ken French responses (raw/, ~850 MB in all on 2026-12-04)")
    pl.add_argument("--endpoint", help="With --raw: only these endpoints, comma separated (e.g. historical-price-eod)")
    pl.add_argument("--from", dest="first", type=date.fromisoformat, help="With --raw: archived on or after this day (UTC)")
    pl.add_argument("--to", dest="last", type=date.fromisoformat, help="With --raw: archived on or before this day (UTC)")
    pl.set_defaults(func=_pull)
    m = data.add_parser("mine", help="List your own tables in data/mine/")
    m.set_defaults(func=_mine)
    g = data.add_parser("gc", help="Clean up old versions")
    g.add_argument("--keep-days", type=int, default=30)
    g.add_argument("--yes", action="store_true", help="Really delete (without it, only list)")
    g.set_defaults(func=_gc)
    ad = data.add_parser("add-delisted", help="Add companies from FMP's delisted list on the three US exchanges")
    ad.add_argument("--from", dest="first", type=date.fromisoformat, default=date(2006, 1, 1))
    ad.add_argument("--budget-gb", type=float, help="Max GB of traffic for this run; stops when reached (the next run continues)")
    ad.add_argument("--symbols", help="Only these symbols, comma separated. For trial runs")
    ad.add_argument("--batch", type=int, default=200)
    ad.set_defaults(func=_add_delisted)
    cat = data.add_parser("catalog", help="Data catalog: range of each table, securities per year, known biases")
    cat.add_argument("--write", type=Path, help="Write to this file (Markdown); prints if not given")
    cat.set_defaults(func=_catalog)


def _load(args, settings) -> int:
    from quantlab.data import load as loader
    first = args.first or loader.default_first(args.years)
    only = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
    version = loader.load(settings.data_root, settings, first, args.last, only, batch=args.batch,
                          # print right away: loading takes a long time, and logs must not sit in a buffer
                          log=lambda m: print(m, flush=True))
    print(f"Load done, data version {version}")
    return 0


def _update(args, settings) -> int:
    from quantlab.data import load as loader
    from quantlab.data.store import Store
    from quantlab.data.update import update
    day = args.date or loader.last_settled_session()
    try:
        report = update(Store(settings.data_root), day, settings, discover=not args.no_discover)
    except DataNotReady as e:
        print(f"Not ready yet: {e}", file=sys.stderr)
        return 2
    except DataCheckFailed as e:
        print(f"Checks failed, nothing committed: {e}", file=sys.stderr)
        _print_checks(e.checks)
        return 1
    if not report.rows:
        print(f"Data is already updated to {report.day}, nothing to do")
        return 0
    print(f"Updated to {report.day}, data version {report.version}; {report.fmp_calls:,} calls, {report.fmp_bytes / 1e6:,.1f} MB")
    for table, n in sorted(report.rows.items()):
        print(f"  {table:<14} {n:>10,} rows")
    _print_checks(report.checks)
    if report.issues:
        print(f"  {len(report.issues)} issues need a look (new securities, inferred symbol changes)")
    return 0


def _french(args, settings, get=None) -> int:
    """Download, compare, and commit a new version if there is a change. known_date is the trading day the data is
    updated to. get: tests pass a fake download function."""
    from quantlab.data.ingest import Context, french
    from quantlab.data.store import Store
    from quantlab.data.update import updated_through
    store = Store(settings.data_root)
    day = updated_through(store)
    if day is None:
        print("The data store is empty. Do the first load first: ql admin data load", file=sys.stderr)
        return 1
    txn = store.begin(note=f"Fama-French factors ({day})")
    ctx = Context(store=store, txn=txn, fmp=None, day=day)
    try:
        french.ingest(ctx, get or french.download)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    print(f"Data version {version}; wrote {ctx.rows.get('ff_factors', 0):,} rows")
    for i in ctx.issues:
        print(f"  Needs a look: {i['kind']} {i['detail']}")
    return 0


def _status(args, settings) -> int:
    from quantlab.data.store import Store
    from quantlab.data.update import updated_through
    store = Store(settings.data_root)
    print(f"Data directory {store.root}, version {store.version}, updated to {updated_through(store) or '(empty)'}")
    for name in store.tables():
        i = store.info(name)
        span = f"{i['min_date']} .. {i['max_date']}" if i["min_date"] else ""
        print(f"  {name:<14} {i['rows']:>12,} rows  {span}")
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
    checks = run_checks(store, day)
    _print_checks(checks)
    return 1 if blocking_failures(checks) else 0


def _print_checks(checks) -> None:
    for c in checks:
        mark = "pass" if c.ok else ("FAIL" if c.level == "block" else "warn")
        print(f"  [{mark}] {c.name} ({'block' if c.level == 'block' else 'warn'}): {c.detail}")


def _split(text: str | None) -> list[str] | None:
    return [x.strip() for x in text.split(",") if x.strip()] if text else None


def _backfill(args, settings) -> int:
    from quantlab.data.backfill import TABLES, backfill
    tables = tuple(_split(args.tables) or TABLES)
    report = backfill(settings.data_root, settings, args.first, tables, batch=args.batch, budget_gb=args.budget_gb,
                      only=_split(args.symbols), log=lambda m: print(m, flush=True))
    print(f"Data version {report.version}")
    for t in tables:
        print(f"  {t:<11} done {report.done.get(t, 0):>6,} securities this run, wrote {report.rows.get(t, 0):>12,} rows, {report.left.get(t, 0):,} left")
    if report.stopped:
        print(f"Not finished: {report.stopped}. Rerun the same command to continue")
        return 3
    return 0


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
            print("Blocking splits are recorded in the database (data_checks); set QCLAB_DATABASE_URL", file=sys.stderr)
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
        print("No database configured (QCLAB_DATABASE_URL)", file=sys.stderr)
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
        print("No database configured (QCLAB_DATABASE_URL)", file=sys.stderr)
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


def _mine(args, settings) -> int:
    from quantlab.data import mine
    tables = mine.names(settings.data_root)
    where = mine.folder(settings.data_root)
    if not tables:
        print(f"{where} has no tables yet. Write one: quantlab.data.mine.save(\"name\", df, settings.data_root); "
              "see the top of quantlab/data/mine.py for the rules")
        return 0
    print(f"{where}:")
    for t in tables:
        span = f"{t['first']:%Y-%m-%d} to {t['last']:%Y-%m-%d}" if t["first"] is not None else "—"
        print(f"  {t['name']}: {t['rows']:,} rows, {span}, columns {', '.join(t['columns'])}")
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


def _catalog(args, settings) -> int:
    from quantlab.data.quality import describe_store
    from quantlab.data.store import Store
    text = describe_store(Store(settings.data_root))
    if args.write:
        args.write.write_text(text)
        print(f"Wrote {args.write}")
    else:
        print(text)
    return 0


def _add_delisted(args, settings) -> int:
    from quantlab.data.backfill import add_delisted
    r = add_delisted(settings.data_root, settings, args.first, batch=args.batch, budget_gb=args.budget_gb,
                     only=_split(args.symbols), log=lambda m: print(m, flush=True))
    print(f"Data version {r.version}; added {r.added:,} securities, {r.left:,} left to do")
    for why, n in sorted(r.skipped.items(), key=lambda kv: -kv[1]):
        print(f"  Skipped: {why} {n:,}")
    for t, n in sorted(r.rows.items()):
        print(f"  Wrote {t:<14} {n:>12,} rows")
    if r.examples:
        print("  Examples: " + ", ".join(r.examples))
    if r.stopped:
        print(f"Not finished: {r.stopped}. Rerun the same command to continue")
        return 3
    return 0
