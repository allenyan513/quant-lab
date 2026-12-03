"""ql paper: paper trading on this laptop, one background node per strategy (quantlab/live/node.py, 2026-12-03).

    ql paper start <name> [--every 10m]   trade the days due now (the first time: open the account, place the first orders),
                                          then start the node in the background; it wakes every 10 minutes and trades each
                                          new day once its data is there
    ql paper list                         every node: running, stopped or crashed, and its account
    ql paper logs <name> [-n 30]          the node's log
    ql paper stop <name>                  stop the node (a tick that is running finishes first); the account stays

The cloud's nightly paper trading is off (quantlab/live/paper.py CLOUD); while it is, `ql admin paper run` refuses and
`enable` only says so (the setting waits in config.json for the cloud to come back):

    ql admin paper enable <strategy>       turn paper trading on in strategies/<strategy>/config.json; it runs every night once merged into main
    ql admin paper list                    strategies with paper_trade.enabled and their running account
    ql admin paper try <strategy> --from D replay a strategy from a day you pick up to the next open, on this laptop only (nothing is stored)
    ql admin paper run <ID> [--date D]     run one night for a strategy (what the daily pipeline does; needs write access to the bucket)
"""
from datetime import date

from quantlab.data import calendar as cal
from quantlab.live.paper import PaperStrategy, _replay, paper_strategies, read_accounts, running, step


def register(user, admin) -> None:
    u = user.add_parser("paper", help="paper trading: a background node per strategy trades it forward on simulated money"
                        ).add_subparsers(dest="paper_command", required=True, metavar="<start|list|logs|stop>")
    st = u.add_parser("start", help="trade the days due now, then keep a background node trading each new day",
                      epilog="examples:\n  uv run ql paper start rsi_dip\n  uv run ql paper start rsi_dip --every 5m",
                      formatter_class=__import__("argparse").RawDescriptionHelpFormatter)
    st.add_argument("name", metavar="<name>", help="a strategy under strategies/")
    st.add_argument("--every", default="10m", help="how often the node wakes up to look for a new day (default 10m; e.g. 90s, 1h)")
    st.set_defaults(func=_start)
    u.add_parser("list", help="every node: running, stopped or crashed, and how its account is doing").set_defaults(func=_nodes)
    lg = u.add_parser("logs", help="the last lines of a node's log")
    lg.add_argument("name", metavar="<name>")
    lg.add_argument("-n", type=int, default=30, help="how many lines (default 30)")
    lg.set_defaults(func=_logs)
    sp = u.add_parser("stop", help="stop a node; its account stays, and `ql paper start` carries it on")
    sp.add_argument("name", metavar="<name>")
    sp.set_defaults(func=_stop)
    _register_admin(admin)                         # registered either way; ql admin paper run refuses while paper.CLOUD is off


def _start(args, settings) -> int:
    from quantlab.cli.strategy import strategy_name
    from quantlab.core import console
    from quantlab.live import node
    try:
        every = node.parse_every(args.every)
    except ValueError as e:
        console.status(False, f"--every {args.every}: {e}")
        return 2
    name = strategy_name(args.name)
    if node.status(settings, name) == node.RUNNING:
        console.status(True, f"{name} has a node running already", f"process {node.read_state(settings, name).get('pid')}")
        console.steps([("See it:", "uv run ql paper list"), ("Its log:", f"uv run ql paper logs {name}")])
        return 0
    print(f"Trading {name} up to today's data (the first time: opening the account and placing the first orders) ...")
    node.folder(settings, name).mkdir(parents=True, exist_ok=True)
    first = node.tick_in_child(settings, name)
    node.log(settings, name, f"{first['state']}: {first['detail']} (ql paper start)")
    if first["state"] == "failed":
        console.status(False, f"{name} could not trade: no node started", first["detail"])
        console.steps([("The whole error:", f"uv run ql paper logs {name}"), ("Check it runs:", f"uv run ql backtest {name}")])
        return 1
    pid = node.spawn(settings, name, every)
    d = node.folder(settings, name)
    console.status(True, f"Paper node started for {name}", f"process {pid}, every {args.every}")
    console.fields([("Now", first["detail"]), ("Last day", first.get("latest") or "-")])
    console.steps([("Every node:", "uv run ql paper list"), ("Its log:", f"uv run ql paper logs {name}"),
                   ("Stop it:", f"uv run ql paper stop {name}")])
    report = d / "report.html"
    console.fields([("Folder", console.rel(d, folder=True)),
                    ("Report", console.rel(report) if report.is_file() else None, "(updated after every new day)")])
    return 0


def _nodes(args, settings) -> int:
    from quantlab.core import console
    from quantlab.live import node
    names = node.nodes(settings)
    if not names:
        console.status(True, "No paper nodes yet")
        console.steps([("Start one:", "uv run ql paper start <name>")])
        return 0
    rows = []
    for name in names:
        acct, index = _account(settings, name)
        stats = (index or {}).get("statistics") or {}
        state = node.read_state(settings, name)
        rows.append([name, node.status(settings, name), (acct or {}).get("start") or "-", (index or {}).get("latest") or "-",
                     f"${float(((index or {}).get('days') or [{}])[-1].get('equity') or 0):,.0f}" if index and index.get("days") else "-",
                     stats.get("Total Return", "-"), stats.get("Benchmark Return", "-"),
                     ((state.get("last_result") or {}).get("state") or "-")])
    console.table([("NAME", "<"), ("NODE", "<"), ("SINCE", "<"), ("LAST DAY", "<"), ("EQUITY", ">"), ("RETURN", ">"),
                   ("SPY", ">"), ("LAST TICK", "<")], rows)
    console.steps([("A node's log:", "uv run ql paper logs <name>"), ("Its report:", "data/paper/<name>/report.html")])
    return 0


def _account(settings, name: str):
    from quantlab.live import paper
    acct = paper.running(paper.read_accounts(settings.data_root, name))
    return acct, (paper.read_days(settings.data_root, name, acct["id"]) if acct else None)


def _logs(args, settings) -> int:
    from quantlab.live import node
    f = node.folder(settings, args.name) / "node.log"
    if not f.is_file():
        print(f"✗ {args.name} has no node log: start one with uv run ql paper start {args.name}", file=__import__("sys").stderr)
        return 1
    for line in f.read_text(encoding="utf-8").splitlines()[-max(1, args.n):]:
        print(line)
    return 0


def _stop(args, settings) -> int:
    from quantlab.core import console
    from quantlab.live import node
    before = node.status(settings, args.name)
    if before in (node.NEVER, node.STOPPED):
        console.status(True, f"{args.name} has no node running", f"({before})")
        return 0
    print(f"Stopping the {args.name} node (a tick that is running finishes first) ...")
    if node.stop(settings, args.name):
        console.status(True, f"{args.name} node stopped", "the account stays: ql paper start carries it on")
        return 0
    console.status(False, f"{args.name} is still finishing a tick", "it stops right after; check with ql paper list")
    return 1


def _register_admin(admin) -> None:
    a = admin.add_parser("paper", help="paper trading: turn it on, the accounts, run a night (the daily pipeline's step), try one on this laptop"
                         ).add_subparsers(dest="paper_command", required=True)
    e = a.add_parser("enable", help="turn paper trading on for a strategy (config.json); it runs every night once merged into main")
    e.add_argument("strategy", help="strategy name, a folder under strategies/")
    e.set_defaults(func=_enable)
    a.add_parser("list", help="strategies with paper_trade.enabled and their running account").set_defaults(func=_list)
    r = a.add_parser("run", help="run one night for a strategy (what the daily pipeline does; needs write access to the bucket)")
    r.add_argument("strategy", help="strategy ID, e.g. momentum_top20")
    r.add_argument("--date", type=date.fromisoformat, help="D, the next trading day (default: the one due now)")
    r.set_defaults(func=_run_cmd)
    t = a.add_parser("try", help="replay a strategy from a day you pick up to the next open, on this laptop only (nothing is stored)")
    t.add_argument("strategy", help="strategy ID or folder")
    t.add_argument("--from", dest="first", type=date.fromisoformat, required=True, help="first trading day")
    t.set_defaults(func=_try)


def _enable(args, settings) -> int:
    from quantlab.core import console
    from quantlab.engine import registry, strategy_config
    folder = registry.STRATEGIES / args.strategy
    if not (folder / "main.py").is_file():
        console.status(False, f"No strategy {args.strategy}", "(a folder under strategies/ with a main.py)")
        return 1
    changed = strategy_config.set_paper_trade(folder, True)
    console.status(True, f"Paper trading {'turned on' if changed else 'was already on'} for {args.strategy}")
    from quantlab.live import paper
    if not paper.CLOUD:
        console.fields([("Note", ("the cloud's nightly paper trading is off for now: this setting waits in config.json. "
                                  f"To paper trade it on this laptop: uv run ql paper start {args.strategy}"))])
    console.steps([("Commit it:", console.rel(folder / "config.json")),
                   ("Merge it:", "a pull request into dev; it runs every night once released to main"),
                   ("Follow it:", "uv run ql admin paper list")])
    return 0


def _list(args, settings) -> int:
    for s in paper_strategies():
        acct = running(read_accounts(settings.data_root, s.id))
        where = f"account {acct['id']} since {acct['start']}, segment {acct['segments'][-1]['n']}" if acct else "starts tonight"
        print(f"{s.id}  code {s.code}  {where}")
    return 0


def _run_cmd(args, settings) -> int:
    from quantlab.data import mirror
    from quantlab.live import paper
    if not paper.CLOUD:
        raise SystemExit("the cloud's paper trading is off (CLOUD in quantlab/live/paper.py): trade on this laptop with "
                         f"uv run ql paper start {args.strategy}")
    from quantlab.data.store import Store
    if mirror.read_only(settings):
        raise SystemExit(f"the source of truth {settings.data_origin} is a read-only endpoint, so nothing could be stored: "
                         "use `ql admin paper try` on a laptop")
    found = {s.id: s for s in paper_strategies()}
    if args.strategy not in found:
        raise SystemExit(f"{args.strategy} does not have paper_trade.enabled; strategies with it: {sorted(found)}")
    day = args.date or cal.grading_day()
    state, detail = step(settings, Store(settings.data_root), found[args.strategy], day)
    print(f"{state}: {detail}")
    return 0


def _try(args, settings) -> int:
    from quantlab.data.store import Store
    from quantlab.engine import registry
    from quantlab.engine.api import resolve_project
    d = resolve_project(args.strategy)
    s = PaperStrategy(d.name, d, registry.code_fingerprint(d) or "")
    day = cal.grading_day()
    print(f"Replaying {s.id} from {args.first} to the open of {day} (paper rules, nothing stored)...")
    st, _ = _replay(Store(settings.data_root), s, args.first, day, None)
    days = st["days"]
    if days:
        first, last = days[0], days[-1]
        print(f"{len(days)} trading days: equity {first['equity']:,.2f} -> {last['equity']:,.2f}; "
              f"{len(st['fills'])} fills; {len(last['positions'])} positions at {last['day']}")
    print(f"Orders for the {day} open: {len(st['open_orders'])}")
    for o in st["open_orders"][:20]:
        print(f"  {o['symbol']:<8} {o['quantity']:>+10g}  {o['tag']}")
    return 0
