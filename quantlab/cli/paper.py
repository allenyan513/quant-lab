"""ql paper: paper trading on this laptop, one background node per strategy (quantlab/live/node.py, 2026-12-03).

    ql paper start <name> [--every 10m]   start the node in the background: it keeps the strategy in memory, trades the days
                                          due now (the first time: opens the account, places the first orders), then wakes
                                          every 10 minutes and trades each new day once its data is there
    ql paper list                         every node: running, stopped, failed or crashed, and its account
    ql paper logs <name> [-n 30]          the node's log
    ql paper stop <name>                  stop the node (a tick that is running finishes first); the account stays

For trying a strategy without keeping an account:

    ql admin paper try <strategy> --from D replay a strategy from a day you pick up to the next open, on this laptop only (nothing is stored)
"""
from datetime import date

from quantlab.cli import console
from quantlab.cli.common import strategy_name
from quantlab.data import calendar as cal
from quantlab.data.store import Store
from quantlab.engine import registry
from quantlab.live import node, paper
from quantlab.live.paper import PaperStrategy, replay


def register(user, admin) -> None:
    u = user.add_parser("paper", help="paper trading: a background node per strategy trades it forward on simulated money"
                        ).add_subparsers(dest="paper_command", required=True, metavar="<start|list|logs|stop>")
    st = u.add_parser("start", help="start a background node that trades the days due now, then each new day",
                      epilog="examples:\n  uv run ql paper start rsi_dip\n  uv run ql paper start rsi_dip --every 5m",
                      formatter_class=__import__("argparse").RawDescriptionHelpFormatter)
    st.add_argument("name", metavar="<name>", help="a strategy under strategies/")
    st.add_argument("--every", default="10m", help="how often the node wakes up to look for a new day (default 10m; e.g. 90s, 1h)")
    st.set_defaults(func=_start)
    u.add_parser("list", help="every node: running, stopped, failed or crashed, and how its account is doing").set_defaults(func=_nodes)
    lg = u.add_parser("logs", help="the last lines of a node's log")
    lg.add_argument("name", metavar="<name>")
    lg.add_argument("-n", type=int, default=30, help="how many lines (default 30)")
    lg.set_defaults(func=_logs)
    sp = u.add_parser("stop", help="stop a node; its account stays, and `ql paper start` carries it on")
    sp.add_argument("name", metavar="<name>")
    sp.set_defaults(func=_stop)
    _register_admin(admin)


def _start(args, settings) -> int:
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
    print(f"Starting the {name} node and trading up to today's data (the first time: opening the account and placing the "
          "first orders) ...")
    node.folder(settings, name).mkdir(parents=True, exist_ok=True)
    pid = node.spawn(settings, name, every)
    first = node.first_result(settings, name)
    if first is not None and first["state"] == "failed" and node.read_state(settings, name).get("failed"):
        console.status(False, f"{name} could not trade: the node stopped", first["detail"])
        console.steps([("The whole error:", f"uv run ql paper logs {name}"), ("Check it runs:", f"uv run ql backtest {name}")])
        return 1
    if first is None and node.status(settings, name) != node.RUNNING:
        console.status(False, f"The {name} node stopped before its first tick", "its log says why")
        console.steps([("Its log:", f"uv run ql paper logs {name}")])
        return 1
    first = first or {"detail": "still on its first tick (a long warm-up or training): it goes on in the background"}
    d = node.folder(settings, name)
    console.status(True, f"Paper node started for {name}", f"process {pid}, every {args.every}")
    console.fields([("Now", first["detail"]), ("Last day", first.get("latest") or "-")])
    console.steps([("Every node:", "uv run ql paper list"), ("Its log:", f"uv run ql paper logs {name}"),
                   ("Stop it:", f"uv run ql paper stop {name}")])
    report = d / "report.html"
    console.fields([("Folder", console.rel(d, folder=True)),
                    ("Report", console.rel(report) if report.is_file() else None, "(updated after every new day)")])
    return 0


def _nodes(args, settings, extra=None) -> int:
    """ql paper list, and ql live list (args.kind; extra: one more column, (title, name -> text))."""
    kind = getattr(args, "kind", paper.PREFIX)
    names = node.nodes(settings, kind)
    if not names:
        console.status(True, f"No {kind} nodes yet")
        console.steps([("Start one:", f"uv run ql {kind} start <name>")])
        return 0
    rows = []
    for name in names:
        acct, index = _account(settings, name, kind)
        stats = (index or {}).get("statistics") or {}
        state = node.read_state(settings, name, kind)
        rows.append([name, node.status(settings, name, kind=kind), (acct or {}).get("start") or "-", (index or {}).get("latest") or "-",
                     f"${float(((index or {}).get('days') or [{}])[-1].get('equity') or 0):,.0f}" if index and index.get("days") else "-",
                     stats.get("Total Return", "-"), stats.get("Benchmark Return", "-"),
                     ((state.get("last_result") or {}).get("state") or "-"), *([extra[1](name)] if extra else [])])
    console.table([("NAME", "<"), ("NODE", "<"), ("SINCE", "<"), ("LAST DAY", "<"), ("EQUITY", ">"), ("RETURN", ">"),
                   ("SPY", ">"), ("LAST TICK", "<"), *([(extra[0], "<")] if extra else [])], rows)
    console.steps([("A node's log:", f"uv run ql {kind} logs <name>"), ("Its report:", f"data/{kind}/<name>/report.html")])
    return 0


def _account(settings, name: str, kind: str = paper.PREFIX):
    acct = paper.running(paper.read_accounts(settings.data_root, name, kind))
    return acct, (paper.read_days(settings.data_root, name, acct["id"], kind) if acct else None)


def _logs(args, settings) -> int:
    kind = getattr(args, "kind", paper.PREFIX)
    f = node.folder(settings, args.name, kind) / "node.log"
    if not f.is_file():
        print(f"✗ {args.name} has no node log: start one with uv run ql {kind} start {args.name}", file=__import__("sys").stderr)
        return 1
    for line in f.read_text(encoding="utf-8").splitlines()[-max(1, args.n):]:
        print(line)
    return 0


def _stop(args, settings) -> int:
    kind = getattr(args, "kind", paper.PREFIX)
    before = node.status(settings, args.name, kind=kind)
    if before in (node.NEVER, node.STOPPED, node.FAILED):
        console.status(True, f"{args.name} has no node running", f"({before})")
        return 0
    print(f"Stopping the {args.name} node (a tick that is running finishes first) ...")
    if node.stop(settings, args.name, kind=kind):
        console.status(True, f"{args.name} node stopped", f"the account stays: ql {kind} start carries it on")
        return 0
    console.status(False, f"{args.name} is still finishing a tick", f"it stops right after; check with ql {kind} list")
    return 1


def _register_admin(admin) -> None:
    a = admin.add_parser("paper", help="paper trading tools: try a strategy on this laptop without keeping an account"
                         ).add_subparsers(dest="paper_command", required=True)
    t = a.add_parser("try", help="replay a strategy from a day you pick up to the next open, on this laptop only (nothing is stored)")
    t.add_argument("strategy", help="strategy ID or folder")
    t.add_argument("--from", dest="first", type=date.fromisoformat, required=True, help="first trading day")
    t.set_defaults(func=_try)


def _try(args, settings) -> int:
    from quantlab.engine.api import resolve_project  # lazy: loads pandas
    d = resolve_project(args.strategy)
    s = PaperStrategy(d.name, d, registry.code_fingerprint(d) or "")
    day = cal.grading_day()
    print(f"Replaying {s.id} from {args.first} to the open of {day} (paper rules, nothing stored)...")
    st, _ = replay(Store(settings.data_root), s, args.first, day)
    days = st["days"]
    if days:
        first, last = days[0], days[-1]
        print(f"{len(days)} trading days: equity {first['equity']:,.2f} -> {last['equity']:,.2f}; "
              f"{len(st['fills'])} fills; {len(last['positions'])} positions at {last['day']}")
    print(f"Orders for the {day} open: {len(st['open_orders'])}")
    for o in st["open_orders"][:20]:
        print(f"  {o['symbol']:<8} {o['quantity']:>+10g}  {o['tag']}")
    return 0
