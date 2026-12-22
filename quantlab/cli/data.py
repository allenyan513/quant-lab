"""ql data (update, node, review, pull, info, versions) and ql admin data (checks, blocked, cleanup, fake data).

    ql data update [--years N] [--symbols A,B] [--source fmp] [--yes]
                                      the first time: fill data/ from FMP with your key (estimate, then hours; rerun to
                                      continue); afterwards: bring it up to the latest close and build the new features
                                      (quantlab/jobs/setup.py)
    ql data node start [--years N] [--yes]
                                      the same work in a Docker container that nobody has to run: the first load, then every
                                      trading day's update (quantlab/live/data_node.py). ql live start starts it too
    ql data node status | logs [-n 30] | stop
    ql data pull [REMOTE] [--version V] [--tables ...] [--raw ...]
                                      pull a version of the remote to local; without REMOTE use the configured master
    ql data info                      the data on this laptop: version, the day it is updated to, each table, your own tables
    ql data versions [REMOTE] [--limit 20]
                                      the remote's versions, newest first, and which one this laptop has
    ql data review                    what the updates left out for a human to judge, one by one, high priority first
                                      (q stops): splits that don't add up, suspect caps, prices and dividends, then the
                                      notes (quantlab/data/review.py)
    ql data review --list             the same list and how many at each priority, asking nothing
    ql data review --json             the queue as JSON for a program (an AI agent): each item with the prices around it,
                                      what each verdict means, and the format of the answer
    ql data review --apply FILE       record a file of verdicts in that format: all checked first, nothing written if
                                      one is wrong; a real verdict must name its source (also how to record a verdict by
                                      hand, or undo "not a stock")

    ql admin data check [--date D]    run the checks on the current data
    ql admin data blocked             whether the data update is stuck, where, and how to release it
                                      (reads the latest checks in jobs/checks/ beside the data)
    ql admin data gc [--keep-days 30] [--yes]
                                      clean up old versions (lists first, deletes only with --yes)
    ql admin data fake <dir> [--companies 80]
                                      make a fake data directory with a few fake backtests (was ql admin fixtures make)

ql data pull is for a laptop whose data is a copy of a master (QUANTLAB_DATA_ORIGIN); everyone else runs ql data update.
"""
import json
import sys
import time
from datetime import date, datetime
from pathlib import Path

from quantlab.cli import console
from quantlab.core import NY
from quantlab.core.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.data import mirror, providers, sync
from quantlab.data.store import Store
from quantlab.engine import registry
from quantlab.jobs.schedule import describe_release, release_plan
from quantlab.live import data_node


def register(user, admin) -> None:
    user_data = user.add_parser("data", help="Data: fill it from your source, judge what updates found, see what it has, pull a version").add_subparsers(
        dest="data_command", required=True)
    data = admin.add_parser("data", help="Data store: check, blocked, clean up, fake data").add_subparsers(dest="data_command", required=True)
    check = data.add_parser("check", help="Run the checks on the current data")
    check.add_argument("--date", type=date.fromisoformat)
    check.set_defaults(func=_check)

    bl = data.add_parser("blocked", help="Whether the data update is blocked, where, and how to release it")
    bl.set_defaults(func=_blocked)
    up = user_data.add_parser("update", help="Fill data/ from a data source (FMP with your own key; the first time: hours, "
                                             "resumable), then bring it up to the latest close")
    up.add_argument("--years", type=float,
                    help="First time only: how many years of history (default 5; 20 takes about as long, on more disk)")
    up.add_argument("--symbols", help="First time only: these symbols alone, comma separated (a quick trial, e.g. AAPL,MSFT)")
    up.add_argument("--source", choices=sorted(providers.SOURCES),
                    help="First time only: where the data comes from (default fmp); later updates use the same one")
    up.add_argument("--yes", action="store_true", help="First time only: start without asking")
    up.add_argument("--fresh", action="store_true", help="Ask the source everything again, instead of reusing what an "
                    "earlier try at the same day already fetched (when the source has fixed something since)")
    up.set_defaults(func=_update)
    nd = user_data.add_parser("node", help="The data node: a Docker container that keeps the data up to date by itself; live nodes "
                                            "only read what it writes").add_subparsers(dest="node_command", required=True,
                                                                                       metavar="<start|status|logs|stop>")
    ns = nd.add_parser("start", help="Start it: with no data yet it runs the first load (it asks first), then updates every trading day")
    ns.add_argument("--years", type=float, help="First time only: how many years of history (default 5)")
    ns.add_argument("--yes", action="store_true", help="First time only: start without asking")
    ns.set_defaults(func=_node_start)
    nd.add_parser("status", help="Whether it runs, what it is doing, the day the data is at").set_defaults(func=_node_status)
    nl = nd.add_parser("logs", help="The last lines of its log")
    nl.add_argument("-n", type=int, default=30, help="how many lines (default 30)")
    nl.set_defaults(func=_node_logs)
    nd.add_parser("stop", help="Stop it and remove its container; the data stays, a first load goes on at the next start"
                  ).set_defaults(func=_node_stop)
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
    rq = user_data.add_parser("review", help="Optional: go through the suspect values the updates left out, high priority "
                                             "first (the most traded stocks), and put back what is right. q stops; "
                                             "your git user name is recorded as the judge")
    rq.add_argument("--list", action="store_true", help="Only list them and count them, ask nothing")
    rq.add_argument("--json", action="store_true", help="Print the queue as JSON (no questions), for a program such as an AI "
                    "agent: each item with the prices around it, and how to answer with --apply")
    rq.add_argument("--apply", type=Path, metavar="FILE", help="Record a JSON file of verdicts (the format is in --json): every "
                    "entry is checked first, nothing is written if one is wrong")
    rq.set_defaults(func=_data_review)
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
        return _fake_data(settings)
    if st == "catch_up":
        if args.years or args.symbols or getattr(args, "source", None):
            print("--years, --symbols and --source are for the first load; this data is already loaded "
                  "(for more years, load into a new data directory)", file=sys.stderr)
            return 2
        return _catch_up(settings, setup, say, getattr(args, "fresh", False))
    if st == "resume":
        version = setup.first_load(settings, log=say)
        return _loaded(version)
    only = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
    years = args.years or setup.DEFAULT_YEARS
    plan = _plan(settings, setup, years, getattr(args, "source", None), only, say)
    print("\nStop it any time with Ctrl-C: the same command continues where it stopped.")
    if not args.yes and not _agreed(read):
        return 1
    src, est, last = plan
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


def _fake_data(settings) -> int:
    console.status(False, "data/ holds the fake data", console.rel(settings.data_root, folder=True))
    console.steps([("Move it away, then run again:", f"mv {console.rel(settings.data_root, folder=True)} data-fake")])
    return 1


def _plan(settings, setup, years: float, source: str | None, only: list[str] | None, say):
    """Check the source with a few requests and print what a first load costs: (source, estimate, last day)."""
    from quantlab.data.load import last_settled_session  # lazy: loads pandas
    setup.check_own_data(settings)
    setup.check_years(years)
    last = last_settled_session()
    first = setup.start_of(years, last)
    src = setup.open_source(settings, source)
    say(f"Checking {src.title} (your key and plan)...")
    setup.probe(src, first)
    est = setup.estimate(src, first, last, only)
    console.fields([("History", f"{first} to {last}"),
                    ("Securities", f"{est.securities:,} listed now" + (f", about {est.delisted:,} delisted since {first.year}" if est.delisted else "")),
                    (f"{src.title} calls", f"about {est.calls:,}"),
                    ("Time", f"about {_hours(est.hours)} at {est.rate} calls a minute (slower if your plan allows fewer)"),
                    ("Disk", f"about {est.disk_gb:g} GB in {console.rel(settings.data_root, folder=True)}")])
    return src, est, last


def _agreed(read=None) -> bool:
    sys.stdout.flush()
    if (read or input)("Start? [y/N] ").strip().lower() in ("y", "yes"):
        return True
    print("Nothing fetched.")
    return False


# -- The data node (quantlab/live/data_node.py) --

def _node_start(args, settings, read=None) -> int:
    from quantlab.jobs import setup  # lazy: loads pandas
    setup.check_own_data(settings)
    st = setup.state(settings)
    if st == "fake":
        return _fake_data(settings)
    if data_node.status(settings) == data_node.RUNNING:
        console.status(True, "The data node is running already")
        return _node_status(args, settings)
    years = None
    if st == "first":
        years = args.years or setup.DEFAULT_YEARS
        _plan(settings, setup, years, None, None, lambda m: print(m, flush=True))
        print("\nIt runs in the background; if it is stopped, the next start goes on where it was. The laptop must stay awake.")
        if not args.yes and not _agreed(read):
            return 1
    elif args.years:
        print("--years is for the first load; this data already has its range", file=sys.stderr)
        return 2
    print("Starting the data node (the first time its Docker image is built, which takes minutes) ...", flush=True)
    container = data_node.start(settings, years)
    console.status(True, "Data node started", f"container {container}")
    port = data_node.read_state(settings).get("port")
    console.steps([("How far it is:", "uv run ql data node logs"),
                   ("Its page (the review of what it left out):", f"http://{data_node.HOST}:{port}"),
                   ("Stop it:", "uv run ql data node stop")])
    return 0


def _node_status(args, settings) -> int:
    state, now = data_node.read_state(settings), data_node.status(settings)
    running = now == data_node.RUNNING
    console.status(running, f"Data node: {now}")
    console.fields([("Data up to", state.get("through")), ("Doing", (state.get("doing") or "nothing due") if running else None),
                    ("Waiting", state.get("waiting") if running else None), ("Since", state.get("started_at") if running else None),
                    ("Page", f"http://{data_node.HOST}:{state['port']}" if running and state.get("port") else None)])
    console.steps([("Its log:", "uv run ql data node logs") if running else ("Start it:", "uv run ql data node start")])
    return 0 if running else 1


def _node_logs(args, settings) -> int:
    f = data_node.folder(settings) / "node.log"
    if not f.is_file():
        print("✗ no data node log yet: start it with uv run ql data node start", file=sys.stderr)
        return 1
    for line in f.read_text(encoding="utf-8").splitlines()[-max(1, args.n):]:
        print(line)
    return 0


def _node_stop(args, settings) -> int:
    print("Stopping the data node ...", flush=True)
    if data_node.stop(settings):
        console.status(True, "Data node stopped", "the data stays; live nodes trade nothing new until it runs again")
    else:
        console.status(True, "No data node was running")
    return 0


def _catch_up(settings, setup, say, fresh: bool = False) -> int:
    try:
        report = setup.catch_up(settings, log=say, fresh=fresh)
    except DataNotReady as e:
        console.status(False, "The data source doesn't have the latest close yet", str(e))
        console.steps([("Try again later:", "uv run ql data update")])
        return 2
    except DataCheckFailed as e:
        from quantlab.data.blocked import blocked, describe_blocked
        console.status(False, "A data check failed: nothing was written")
        b = blocked(settings)                  # the checks catch_up just recorded, with how to release each
        print(describe_blocked(b) if b else "\n".join(_check_lines(e.checks)))
        if b and b["pending"]:
            console.steps([("Judge them:", "uv run ql data review"),
                           ("Then run it again (it reuses what this try fetched):", "uv run ql data update")])
        else:
            console.steps([("Then run it again (it reuses what this try fetched; --fresh to ask the source again):",
                            "uv run ql data update")])
        return 1
    store = Store(settings.data_root)
    from quantlab.data.update import updated_through  # lazy: loads pandas
    if report is None:
        console.status(True, f"Already up to date: data through {updated_through(store)}", f"version {store.version}")
    else:
        console.status(True, f"Updated to {report.day}", f"version {report.version}, {report.fmp_calls:,} calls to the data source")
    _waiting(settings, store)
    return 0


def _waiting(settings, store) -> None:
    """One line on what was left out by default after an update (quantlab/data/review.py), and the command to look."""
    from quantlab.data import review  # lazy: loads pandas
    n = review.counts(review.queue(settings, store))
    unjudged = n["unjudged"]
    words = [f"{n['splits_out']} split{'s' * (n['splits_out'] != 1)}" if n["splits_out"] else "",
             f"{n['left_out']} run{'s' * (n['left_out'] != 1)} of values" if n["left_out"] else "",
             f"{unjudged} not looked at yet" if unjudged else ""]
    if any(words):
        console.steps([((f"Suspect, so left out: {', '.join(w for w in words if w)}; {n['high']} high priority "
                        "(optional: look at them)"), "uv run ql data review")])
    if n["note"]:
        console.steps([(f"{n['note']} note{'s' * (n['note'] != 1)} (new securities, ...):", "uv run ql data review")])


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
    print("\n".join(_check_lines(checks)))


def _check_lines(checks) -> list[str]:
    return [f"  [{'pass' if c.ok else ('FAIL' if c.level == 'block' else 'warn')}] {c.name} "
            f"({'block' if c.level == 'block' else 'warn'}): {c.detail}" for c in checks]


def _split(text: str | None) -> list[str] | None:
    return [x.strip() for x in text.split(",") if x.strip()] if text else None


def _blocked(args, settings) -> int:
    from quantlab.data.blocked import blocked, describe_blocked
    b = blocked(settings)
    plan = None if b is None else release_plan(settings.data_root, datetime.now(NY))
    print(describe_blocked(b))
    if plan is not None:
        print(describe_release(plan, b["pending"], any(c["fix"] == "code" for c in b["checks"])))
    return 0 if b is None else 2


# what each answer means, shown with every item (quantlab/data/review.py); LEFT_OUT for what was left out by default
LEFT_OUT = {
    "split": "r = the split is right: it is fetched again and written back at the next update; w or s = keep it out",
    "cap": "r = the market cap is right: put it back from the next update; w or s = keep it out",
    "price": "r = the price is right: put it back from the next update; w or s = keep it out",
    "dividend": "r = the dividend was paid: put it back from the next update; w or s = keep it out",
}
MEANING = {
    "split": "r = the split is right, let it through; w = the split is wrong: it is left out of the data and prices "
             "adjust as if it never happened",
    "cap": "r = the market cap is right; w = it is wrong: every read leaves it out from the next update",
    "price": "r = the price is right; w = it is wrong: every read leaves it out from the next update",
    "dividend": "r = the dividend was paid; w = the amount is wrong: not paid, not in total returns from the next update",
    "note": "s = seen, close it; k = keep it open",
}
LIST_ROWS = 50                        # ql data review --list shows this many rows (the queue is in order, high priority first)
NOT_A_STOCK = "n = it is not a stock at all (a bond, a note): no longer tracked or asked about from the next update"


def _data_review(args, settings, read=None) -> int:
    """ql data review: everything an update left for a human, one item at a time, high priority first."""
    from quantlab.data import review  # lazy: loads pandas
    if getattr(args, "apply", None) is not None:
        return _apply(args, settings)
    store = Store(settings.data_root)
    items = review.queue(settings, store)
    if getattr(args, "json", False):          # for a program: JSON on stdout, nothing else (an empty queue too)
        print(json.dumps(review.to_json(store, items), ensure_ascii=False, indent=1))
        return 0
    if not review.swept(settings):
        console.status(False, "This data was never swept for suspect values, so none are listed yet",
                       "the next daily run in the cloud sweeps it once" if mirror.enabled(settings)   # a laptop doesn't update it
                       else "the next update sweeps it once: uv run ql data update")
        if not items:
            return 0
    if not items:
        console.status(True, "Nothing left out, no notes")
        return 0
    c = review.counts(items)
    summary = (f"{len(items)} to look at: {c['high']} high, {c['medium']} medium, {c['low']} low priority left out"
               + (f", {c['unjudged']} that stopped an update" if c["unjudged"] else "") + f", {c['note']} notes")
    if args.list or (read is None and not sys.stdin.isatty()):
        rows = [[i.title, i.priority or "-", i.symbol or "-", _span(i),
                 i.reason if i.note_id is None else f"#{i.note_id} {i.reason}"] for i in items[:LIST_ROWS]]
        console.table([("WHAT", "<"), ("PRIORITY", "<"), ("SYMBOL", "<"), ("DAY", "<"), ("WHY", "<")], rows)
        if len(items) > LIST_ROWS:
            print(f"... and {len(items) - LIST_ROWS} more, lower priority (all of them: uv run ql data review --json)")
        print(summary)
        console.steps([("Look at them one by one (q stops):", "uv run ql data review")])
        return 0
    by = _git_name()
    if not by:
        print("Set who judges: git config --global user.name \"Your Name\"", file=sys.stderr)
        return 2
    print(f"{summary}. High priority first; q stops at any time, s skips.")
    read = read or input
    done = {"real": 0, "wrong": 0, "seen": 0, "not a stock": 0}
    dropped: set[int] = set()
    for n, item in enumerate(items, 1):
        if item.kind != "note" and item.sid in dropped:
            continue
        print(f"\n[{n}/{len(items)}] {item.title}  {item.symbol or ''}  {_span(item)}"
              f"{f'  ({item.priority} priority)' if item.priority else ''}".rstrip())
        print(f"  {item.reason}")
        _print_prices(review.around(store, item))
        print(f"  {(LEFT_OUT if item.left_out else MEANING)[item.kind]}")
        if item.kind != "note":
            print(f"  {NOT_A_STOCK}")
        keys = "s/k/q" if item.kind == "note" else "r/w/n/s/q"
        while True:
            try:
                answer = read(f"  ({'seen, keep' if item.kind == 'note' else 'real, wrong, not a stock, skip'}, quit) "
                              f"[{keys}] > ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = "q"
            if answer in keys.split("/"):
                break
        if answer == "q":
            break
        if item.kind == "note":
            if answer == "s":
                review.close_note(settings, item.note_id, by)
                done["seen"] += 1
        elif answer == "n":
            review.not_a_stock(settings, item, by)
            dropped.add(item.sid)
            done["not a stock"] += 1
        elif answer in ("r", "w"):
            verdict = "real" if answer == "r" else "wrong"
            review.judge(settings, item, verdict, by)
            done[verdict] += 1
    print()
    console.status(True, f"{done['real']} real, {done['wrong']} wrong, {done['not a stock']} not a stock, "
                         f"{done['seen']} notes closed",
                   "verdicts in " + console.rel(Path(settings.data_root) / "reviews.csv"))
    if done["real"] or done["wrong"] or done["not a stock"]:
        console.steps([("They take effect at the next update; run it now if it was stopped:", "uv run ql data update")])
    return 0


def _apply(args, settings) -> int:
    """ql data review --apply FILE: record a file of verdicts (quantlab/data/review.py apply)."""
    from quantlab.data import review  # lazy: loads pandas
    try:
        doc = json.loads(args.apply.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"Can't read {args.apply}: {e}", file=sys.stderr)
        return 2
    by = (doc.get("by") if isinstance(doc, dict) else None) or _git_name()     # the file's "by" (an agent), else you
    done = review.apply(settings, Store(settings.data_root), doc, by=by)
    console.status(True, f"{done.verdicts} verdicts recorded ({done.days} trading days), {done.notes_closed} notes closed",
                   "verdicts in " + console.rel(Path(settings.data_root) / "reviews.csv"))
    if done.verdicts and mirror.enabled(settings):
        print("They are in the bucket now and take effect at the next daily run in the cloud.")
    elif done.verdicts:
        console.steps([("They take effect at the next update:", "uv run ql data update")])
    return 0


def _span(item) -> str:
    if item.first is None:
        return "-"
    return str(item.first) if item.last in (None, item.first) else f"{item.first} to {item.last}"


def _print_prices(x) -> None:
    """The prices around an item: the item's own days marked with >."""
    if x.empty:
        return
    caps = x["market_cap"].notna().any()
    for r in x.itertuples(index=False):
        cap = f"  cap ${r.market_cap / 1e9:,.2f}B" if caps and r.market_cap == r.market_cap and r.market_cap else ""
        split = f"  split {r.ratio:g}" if r.ratio == r.ratio and r.ratio is not None else ""
        div = f"  dividend {r.dividend:,.4g}" if r.dividend == r.dividend and r.dividend is not None else ""
        print(f"  {'>' if r.flagged else ' '} {r.date:%Y-%m-%d}  {r.close:>12,.4g}{cap}{split}{div}")


def _git_name() -> str | None:
    try:
        return registry.git_author()
    except QuantLabError:
        return None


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
