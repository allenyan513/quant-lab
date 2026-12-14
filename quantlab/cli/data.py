"""ql data (update, pull, info, versions) and ql admin data (checks, reviews, cleanup, fake data).

    ql data update [--years N] [--symbols A,B] [--source fmp] [--yes]
                                      the first time: fill data/ from FMP with your key (estimate, then hours; rerun to
                                      continue); afterwards: bring it up to the latest close and build the new features
                                      (quantlab/jobs/setup.py)
    ql data pull [REMOTE] [--version V] [--tables ...] [--raw ...]
                                      pull a version of the remote to local; without REMOTE use the configured master
    ql data info                      the data on this laptop: version, the day it is updated to, each table, your own tables
    ql data versions [REMOTE] [--limit 20]
                                      the remote's versions, newest first, and which one this laptop has

    ql admin data check [--date D]    run the checks on the current data
    ql admin data blocked             whether the data update is stuck, where, and how to release it
                                      (reads the latest checks in jobs/checks/ beside the data)
    ql admin data suspects --kind cap|price|split [--from D] [--to D]
                                      list suspect caps, prices not yet judged, or splits keeping a stock quarantined
    ql admin data review --kind cap|price|split --symbol S --from D [--to D] --verdict real|wrong --by NAME [--note T]
                                      record a verdict
    ql admin data gc [--keep-days 30] [--yes]
                                      clean up old versions (lists first, deletes only with --yes)
    ql admin data fake <dir> [--companies 80]
                                      make a fake data directory with a few fake backtests (was ql admin fixtures make)

ql data pull is for a laptop whose data is a copy of a master (QUANTLAB_DATA_ORIGIN); everyone else runs ql data update.
"""
import sys
import time
from datetime import date, datetime
from pathlib import Path

from quantlab.cli import console
from quantlab.core import NY
from quantlab.core.errors import DataCheckFailed, DataNotReady
from quantlab.data import mirror, providers, sync
from quantlab.data.store import Store
from quantlab.jobs.schedule import describe_release, release_plan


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
                     help="split: quarantined stocks whose split has no verdict yet")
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
    up = user_data.add_parser("update", help="Fill data/ from a data source (FMP with your own key; the first time: hours, "
                                             "resumable), then bring it up to the latest close")
    up.add_argument("--years", type=float,
                    help="First time only: how many years of history (default 5; 20 takes about as long, on more disk)")
    up.add_argument("--symbols", help="First time only: these symbols alone, comma separated (a quick trial, e.g. AAPL,MSFT)")
    up.add_argument("--source", choices=sorted(providers.SOURCES),
                    help="First time only: where the data comes from (default fmp); later updates use the same one")
    up.add_argument("--yes", action="store_true", help="First time only: start without asking")
    up.set_defaults(func=_update)
    pl = user_data.add_parser("pull", help="Pull a version of a master copy (QUANTLAB_DATA_ORIGIN) to local")
    pl.add_argument("remote", nargs="?", help="gs://<bucket>[/<prefix>] or a data directory; "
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
    from quantlab.data import mine  # lazy: loads pandas
    from quantlab.data.update import updated_through  # lazy: loads pandas
    if not (Path(settings.data_root) / "CURRENT").exists():
        console.status(False, "No data on this laptop yet", console.rel(settings.data_root, folder=True))
        console.steps([("Fill it from FMP:", "uv run ql data update")])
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


def _update(args, settings, read=None) -> int:
    """ql data update: the first load (estimate, ask, run the stages) or catching up, as quantlab/jobs/setup.py decides."""
    from quantlab.jobs import setup  # lazy: loads pandas
    say = lambda m: print(m, flush=True)       # noqa: E731 -- hours of output: never sit in a buffer
    st = setup.state(settings)
    if st == "fake":
        console.status(False, "data/ holds the fake data", console.rel(settings.data_root, folder=True))
        console.steps([("Move it away, then run again:", f"mv {console.rel(settings.data_root, folder=True)} data-fake")])
        return 1
    if st == "catch_up":
        if args.years or args.symbols or getattr(args, "source", None):
            print("--years, --symbols and --source are for the first load; this data is already loaded "
                  "(for more years, load into a new data directory)", file=sys.stderr)
            return 2
        return _catch_up(settings, setup, say)
    if st == "resume":
        version = setup.first_load(settings, log=say)
        return _loaded(version)
    from quantlab.data.load import last_settled_session  # lazy: loads pandas
    only = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
    years = args.years or setup.DEFAULT_YEARS
    setup.check_own_data(settings)
    setup.check_years(years)
    last = last_settled_session()
    first = setup.start_of(years, last)
    src = setup.open_source(settings, getattr(args, "source", None))
    say(f"Checking {src.title} (your key and plan)...")
    setup.probe(src, first)
    est = setup.estimate(src, first, last, only)
    console.fields([("History", f"{first} to {last}"),
                    ("Securities", f"{est.securities:,} listed now" + (f", about {est.delisted:,} delisted since {first.year}" if est.delisted else "")),
                    (f"{src.title} calls", f"about {est.calls:,}"),
                    ("Time", f"about {_hours(est.hours)} at {est.rate} calls a minute (slower if your plan allows fewer)"),
                    ("Disk", f"about {est.disk_gb:g} GB in {console.rel(settings.data_root, folder=True)}")])
    print("\nStop it any time with Ctrl-C: the same command continues where it stopped.")
    sys.stdout.flush()
    if not args.yes and (read or input)("Start? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Nothing fetched.")
        return 1
    started = time.monotonic()

    def progress(m: str) -> None:              # the loaders say "N calls so far": add how far along the estimate that is
        if m.startswith("  ") and "calls" in m and src.calls and est.calls:
            done = min(src.calls / est.calls, 0.99)
            left = (time.monotonic() - started) / done * (1 - done) / 3600 if done > 0.02 else None
            m += f"  [{done:.0%}" + (f", about {_hours(left)} left]" if left is not None else "]")
        say(m)

    from quantlab.data.ingest import french  # lazy: loads pandas
    version = setup.first_load(settings, years, last, only, source=src, french_get=french.download, log=progress)
    return _loaded(version)


def _catch_up(settings, setup, say) -> int:
    try:
        report = setup.catch_up(settings, log=say)
    except DataNotReady as e:
        console.status(False, "The data source doesn't have the latest close yet", str(e))
        console.steps([("Try again later:", "uv run ql data update")])
        return 2
    except DataCheckFailed as e:
        console.status(False, "A data check failed: nothing was written")
        _print_checks(e.checks)
        console.steps([("See where it is stuck:", "uv run ql admin data blocked")])
        return 1
    store = Store(settings.data_root)
    from quantlab.data.update import updated_through  # lazy: loads pandas
    if report is None:
        console.status(True, f"Already up to date: data through {updated_through(store)}", f"version {store.version}")
    else:
        console.status(True, f"Updated to {report.day}", f"version {report.version}, {report.fmp_calls:,} calls to the data source")
        if report.issues:
            print(f"  {len(report.issues)} things need a look (new securities, inferred symbol changes): data/jobs/issues.json")
    return 0


def _loaded(version: str) -> int:
    console.status(True, "Data loaded", f"version {version}")
    console.steps([("See what you have:", "uv run ql data info"), ("Make a strategy:", "uv run ql new"),
                   ("Every day after the close:", "uv run ql data update")])
    return 0


def _hours(h: float) -> str:
    minutes = max(1, round(h * 60))
    return f"{minutes} minute{'s' * (minutes > 1)}" if h < 1 else f"{h:.1f} hours"


def _versions(args, settings) -> int:
    """ql data versions: the remote's versions, so one can be pulled with --version (quantlab/data/sync.py versions())."""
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
    from quantlab.data.quality import blocking_failures, run_checks  # lazy: loads pandas
    from quantlab.data.update import updated_through  # lazy: loads pandas
    store = Store(settings.data_root)
    day = args.date or updated_through(store)
    if day is None:
        print("The data store is empty", file=sys.stderr)
        return 1
    from quantlab.data.quality import FileReviews  # lazy: loads pandas
    checks = run_checks(store, day, reviews=FileReviews(settings))   # a split or value a human already judged is not a failure
    _print_checks(checks)
    return 1 if blocking_failures(checks) else 0


def _print_checks(checks) -> None:
    for c in checks:
        mark = "pass" if c.ok else ("FAIL" if c.level == "block" else "warn")
        print(f"  [{mark}] {c.name} ({'block' if c.level == 'block' else 'warn'}): {c.detail}")


def _split(text: str | None) -> list[str] | None:
    return [x.strip() for x in text.split(",") if x.strip()] if text else None


def _suspects(args, settings) -> int:
    from quantlab.data.quality import FileReviews, describe_suspects, suspects  # lazy: loads pandas
    reviews = FileReviews(settings)
    if args.kind == "split":
        from quantlab.data.quarantine import unjudged_splits  # lazy: loads pandas
        print(describe_suspects(unjudged_splits(Store(settings.data_root), reviews), "split"))
        return 0
    s = suspects(Store(settings.data_root), args.kind, reviews, first=args.first, last=args.last)
    print(describe_suspects(s, args.kind))
    return 0


def _blocked(args, settings) -> int:
    from quantlab.data.blocked import blocked, describe_blocked
    b = blocked(settings)
    plan = None if b is None else release_plan(settings.data_root, datetime.now(NY))
    print(describe_blocked(b))
    if plan is not None:
        print(describe_release(plan, b["pending"], any(c["fix"] == "code" for c in b["checks"])))
    return 0 if b is None else 2


def _review(args, settings) -> int:
    from quantlab.data.quality import set_verdict_range, sids_of  # lazy: loads pandas
    sid = sids_of(Store(settings.data_root), [args.symbol]).get(args.symbol)
    if sid is None:
        print(f"Symbol not found: {args.symbol}", file=sys.stderr)
        return 1
    n = set_verdict_range(settings, args.kind, sid, args.first, args.last or args.first, args.verdict, args.by, args.note)
    print(f"{args.symbol} (sid {sid}): recorded verdict {args.verdict} for {n} trading days")
    return 0


def _pull(args, settings) -> int:
    remote = args.remote or settings.data_origin
    if not remote:
        print("No remote: pass a REMOTE, or set QUANTLAB_DATA_ORIGIN in .env", file=sys.stderr)
        return 2
    if not args.raw and (args.endpoint or args.first or args.last):
        print("--endpoint, --from and --to choose raw files: add --raw", file=sys.stderr)
        return 2
    src = sync.remote_of(remote)
    report = sync.pull(src, settings.data_root, args.version, _split(args.tables))
    # we pulled the master itself: remember it, so other files used later (models, run directories) are also downloaded
    # from it
    if remote == settings.data_origin:
        (Path(settings.data_root) / mirror.MARK).write_text(remote + "\n")
    print(f"Pulled version {report.version}: downloaded {report.downloaded:,} files ({report.bytes / 1e6:,.1f} MB), "
          f"{report.skipped:,} already local")
    if args.raw:
        raw = sync.pull_raw(src, settings.data_root, _split(args.endpoint), args.first, args.last)
        print(f"Raw: downloaded {raw.downloaded:,} files ({raw.bytes / 1e6:,.1f} MB), {raw.skipped:,} already local, "
              f"under {Path(settings.data_root) / 'raw'}")
    return 0


def _fake(args, settings) -> int:
    from quantlab.testing.fixtures import make_runs, make_store  # lazy: loads pandas
    if (args.root / "CURRENT").exists():
        print(f"{args.root} is already a data directory; not overwriting", file=sys.stderr)
        return 1
    store = make_store(args.root, companies=args.companies)
    runs = make_runs(store)
    print(f"Fake data in {store.root} (version {store.version}), {len(runs)} fake backtest directories")
    return 0


def _gc(args, settings) -> int:
    report = sync.gc(settings.data_root, keep_days=args.keep_days, yes=args.yes)
    print(f"Keeping {len(report.keep)} versions; {'deleted' if report.deleted else 'would delete'} {len(report.drop_manifests)} versions, "
          f"{len(report.drop_files):,} data files ({report.bytes / 1e6:,.1f} MB)")
    for rel in report.drop_files[:20]:
        print(f"  {rel}")
    if not report.deleted and (report.drop_files or report.drop_manifests):
        print("Add --yes to really delete")
    return 0
