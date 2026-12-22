"""ql live: a strategy trades forward from this laptop, one background node per strategy and broker (quantlab/live/node.py).

    ql live start <name> [--broker sim|ibkr] [--every 10m]
                                         start the node in the background: it keeps the strategy in memory, trades the days due
                                         now (the first time: opens the account, places the first orders), then wakes every 10
                                         minutes and trades each new day once its data is there
                                             sim   (the default) simulated money: the orders fill at the next open's price
                                             ibkr  your IBKR paper account (DU...) through IB Gateway: the node sends each
                                                   open's orders itself, as market-on-open orders. Nobody is asked
                                         A live node only reads the data: the data node (ql data node) is started too when it
                                         is not running
    ql live list                         every node: its broker, running or not, its account, its API's port, the next open's orders
    ql live logs <name> [-n 30]          the node's log
    ql live stop <name>                  stop the node (a tick that is running finishes first); the account stays, and orders
                                         already sent to IBKR stay there
    ql live check                        connect to IB Gateway (read-only): the account, its money and positions

A running node answers over HTTP, read-only, on 127.0.0.1 and its own port (quantlab/live/api.py): /status, /account,
/orders, /fills, /days, /logs, and /docs for the list. logs and stop take --broker when the strategy has a node on both. The IBKR account is QUANTLAB_IB_ACCOUNT in .env; IB Gateway
runs on this laptop, logged in to that paper account.

Before 2026-12-21 the simulated broker was its own command, `ql paper`, and an IBKR node's orders waited for `ql live send`.

For trying a strategy without keeping an account:

    ql admin live try <strategy> --from D   replay a strategy from a day you pick up to the next open, on simulated money (nothing is stored)
"""
import argparse
import sys
from datetime import date

from quantlab.cli import console
from quantlab.cli.common import strategy_name
from quantlab.core.errors import QuantLabError
from quantlab.data import calendar as cal
from quantlab.data.store import Store
from quantlab.engine import registry
from quantlab.live import data_node, docker, ibkr, node, paper, trade
from quantlab.live.paper import SIM
from quantlab.live.trade import IBKR


def register(user, admin) -> None:
    u = user.add_parser("live", help="live trading: a background node trades a strategy forward, on simulated money or an IBKR paper account"
                        ).add_subparsers(dest="live_command", required=True, metavar="<start|list|logs|stop|check>")
    st = u.add_parser("start", help="start a background node that trades the days due now, then each new day",
                      epilog="examples:\n  uv run ql live start rsi_dip\n  uv run ql live start rsi_dip --broker ibkr\n"
                             "  uv run ql live start rsi_dip --every 5m",
                      formatter_class=argparse.RawDescriptionHelpFormatter)
    st.add_argument("name", metavar="<name>", help="a strategy under strategies/")
    st.add_argument("--broker", choices=node.BROKERS, default=SIM,
                    help="sim (default): simulated money. ibkr: your IBKR paper account; the node sends the orders itself")
    st.add_argument("--every", default="10m", help="how often the node wakes up to look for a new day (default 10m; e.g. 90s, 1h)")
    st.set_defaults(func=_start)
    u.add_parser("list", help="every node: its broker, running or not, how its account is doing, the next open's orders").set_defaults(func=_list)
    lg = u.add_parser("logs", help="the last lines of a node's log")
    lg.add_argument("name", metavar="<name>")
    lg.add_argument("--broker", choices=node.BROKERS, help="which node, when the strategy has one on both")
    lg.add_argument("-n", type=int, default=30, help="how many lines (default 30)")
    lg.set_defaults(func=_logs)
    sp = u.add_parser("stop", help="stop a node; its account stays, and `ql live start` carries it on")
    sp.add_argument("name", metavar="<name>")
    sp.add_argument("--broker", choices=node.BROKERS, help="which node, when the strategy has one on both")
    sp.set_defaults(func=_stop)
    u.add_parser("check", help="connect to IB Gateway (read-only): the account, its money and positions").set_defaults(func=_check)

    a = admin.add_parser("live", help="live trading tools: try a strategy on this laptop without keeping an account"
                         ).add_subparsers(dest="live_command", required=True)
    t = a.add_parser("try", help="replay a strategy from a day you pick up to the next open, on simulated money (nothing is stored)")
    t.add_argument("strategy", help="strategy ID or folder")
    t.add_argument("--from", dest="first", type=date.fromisoformat, required=True, help="first trading day")
    t.set_defaults(func=_try)


def _broker(settings, name: str, asked: str | None) -> str:
    """Which of a strategy's nodes logs and stop mean: the one asked for, else the only one it has (sim when it has none)."""
    if asked:
        return asked
    have = [b for n, b in node.nodes(settings) if n == name]
    if len(have) > 1:
        raise QuantLabError(f"{name} has a node on {' and on '.join(have)}", fix=f"say which: --broker {have[0]}")
    return have[0] if have else SIM


def _start(args, settings) -> int:
    try:
        every = node.parse_every(args.every)
    except ValueError as e:
        console.status(False, f"--every {args.every}: {e}")
        return 2
    name, broker = strategy_name(args.name), args.broker
    me = f"{name}{node.flag(broker)}"                 # what the next commands need to mean this node
    if node.status(settings, name, broker=broker) == node.RUNNING:
        console.status(True, f"{name} has a node running on {broker} already", f"container {docker.container(name, broker)}")
        console.steps([("See it:", "uv run ql live list"), ("Its log:", f"uv run ql live logs {me}")])
        return 0
    on = "simulated money"
    if broker == IBKR:                                # before any node: the Gateway is there, the account is a paper one and free
        gateway = trade.connect(settings)
        try:
            real = gateway.account()
            trade.check_free(settings.data_root, name, real.account)
        finally:
            gateway.close()
        on = f"{real.account} (net liq ${real.net_liq:,.0f}); it sends each open's orders to IBKR itself"
    if not docker.has_image():
        print("Building the node's Docker image (only the first time takes minutes: it downloads QuantLab's dependencies) ...")
    if data_node.ensure(settings):
        console.status(True, "Data node started: it keeps the data up to date, live nodes only read it",
                       "uv run ql data node status")
    print(f"Starting the {name} node on {on}, and trading up to today's data (the first time: opening the account and "
          "placing the first orders) ...")
    d = node.folder(settings, name, broker)
    d.mkdir(parents=True, exist_ok=True)
    container = node.spawn(settings, name, every, broker)
    first = node.first_result(settings, name, broker=broker)
    if first is not None and first["state"] == "failed" and node.read_state(settings, name, broker).get("failed"):
        node.stop(settings, name, broker=broker)       # its container is still there, doing nothing: remove it
        console.status(False, f"{name} could not trade: the node stopped", first["detail"])
        console.steps([("The whole error:", f"uv run ql live logs {me}"), ("Check it runs:", f"uv run ql backtest {name}")])
        return 1
    if first is None and node.status(settings, name, broker=broker) != node.RUNNING:
        console.status(False, f"The {name} node stopped before its first tick", "its log says why")
        console.steps([("Its log:", f"uv run ql live logs {me}")])
        return 1
    first = first or {"detail": "still on its first tick (a long warm-up or training): it goes on in the background"}
    console.status(True, f"Node started for {name} on {broker}", f"container {container}, every {args.every}")
    port = node.read_state(settings, name, broker).get("port")
    console.fields([("Now", first["detail"]), ("Last day", first.get("latest") or "-"),
                    ("API", f"http://127.0.0.1:{port}" if port else None, "(read-only: /status, /account, /orders; /docs lists them)")])
    if broker == IBKR:
        w = trade.waiting(settings.data_root, name)
        if w is not None:
            _show(name, w)
    console.steps([("Every node:", "uv run ql live list"), ("Its log:", f"uv run ql live logs {me}"),
                   ("Stop it:", f"uv run ql live stop {me}")])
    report = d / "report.html"
    console.fields([("Folder", console.rel(d, folder=True)),
                    ("Report", console.rel(report) if report.is_file() else None, "(updated after every new day)")])
    return 0


def _show(name: str, w: dict) -> None:
    """The orders an IBKR account's last day left for the next open, and whether the node has sent them."""
    state = f"sent ({console.rel(w['sent'])})" if w["sent"] else "not sent yet"
    console.status(True, f"{name}: {len(w['orders'])} orders for the {w['open']} open", f"{w['broker'] or '-'}, {state}")
    if w["orders"]:
        print()
        console.table([("ACTION", "<"), ("SYMBOL", "<"), ("SHARES", ">"), ("TAG", "<")],
                      [("BUY" if o["quantity"] > 0 else "SELL", o["symbol"], f"{abs(o['quantity']):,g}", o["tag"] or "-")
                       for o in w["orders"]])
    if w["skipped"]:
        console.lines("Left out", [f"{s['symbol']} {s['quantity']:+,g}: {s['why']}" for s in w["skipped"]])


def _list(args, settings) -> int:
    found = node.nodes(settings)
    if not found:
        console.status(True, "No nodes yet")
        console.steps([("Start one:", "uv run ql live start <name>")])
        return 0
    rows = []
    for name, broker in found:
        acct, index = _account(settings, name, broker)
        stats = (index or {}).get("statistics") or {}
        state = node.read_state(settings, name, broker)
        rows.append([name, broker, node.status(settings, name, broker=broker), (acct or {}).get("start") or "-",
                     (index or {}).get("latest") or "-",
                     f"${float(((index or {}).get('days') or [{}])[-1].get('equity') or 0):,.0f}" if index and index.get("days") else "-",
                     stats.get("Total Return", "-"), stats.get("Benchmark Return", "-"),
                     ((state.get("last_result") or {}).get("state") or "-"),
                     f":{state['port']}" if state.get("port") and _running(settings, name, broker) else "-",
                     _next_open(settings, name, broker)])
    console.table([("NAME", "<"), ("BROKER", "<"), ("NODE", "<"), ("SINCE", "<"), ("LAST DAY", "<"), ("EQUITY", ">"), ("RETURN", ">"),
                   ("SPY", ">"), ("LAST TICK", "<"), ("API", "<"), ("NEXT OPEN", "<")], rows)
    if not settings.cloud:
        console.fields([("Data node", data_node.status(settings), f"(data up to {data_node.read_state(settings).get('through') or '-'})")])
    console.steps([("A node's log:", "uv run ql live logs <name>"), ("Its report:", "data/live/<name>/<broker>/report.html"),
                   ("Ask a running node:", "curl http://127.0.0.1<API>/status  (also /account, /orders, /docs)")])
    return 0


def _running(settings, name: str, broker: str) -> bool:
    """A node answers on its port only while it runs."""
    return node.status(settings, name, broker=broker) == node.RUNNING


def _next_open(settings, name: str, broker: str) -> str:
    """An IBKR node's orders for the open after its last day, and whether it has sent them (short: the table is wide).
    Simulated orders are sent nowhere: -."""
    if broker != IBKR:
        return "-"
    w = trade.waiting(settings.data_root, name)
    if w is None or not w["orders"]:
        return "-"
    return f"{len(w['orders'])} " + ("sent" if w["sent"] else "not sent")


def _account(settings, name: str, broker: str = SIM):
    acct = paper.running(paper.read_accounts(settings.data_root, name, broker))
    return acct, (paper.read_days(settings.data_root, name, acct["id"], broker) if acct else None)


def _logs(args, settings) -> int:
    broker = _broker(settings, args.name, args.broker)
    f = node.folder(settings, args.name, broker) / "node.log"
    if not f.is_file():
        print(f"✗ {args.name} has no node log: start one with uv run ql live start {args.name}{node.flag(broker)}", file=sys.stderr)
        return 1
    for line in f.read_text(encoding="utf-8").splitlines()[-max(1, args.n):]:
        print(line)
    return 0


def _stop(args, settings) -> int:
    broker = _broker(settings, args.name, args.broker)
    before = node.status(settings, args.name, broker=broker)
    if before in (node.NEVER, node.STOPPED, node.FAILED):
        node.stop(settings, args.name, broker=broker)                 # a failed node's container is still there: remove it
        console.status(True, f"{args.name} has no node running", f"({before})")
        return 0
    print(f"Stopping the {args.name} node (a tick that is running finishes first) ...")
    if node.stop(settings, args.name, broker=broker):
        console.status(True, f"{args.name} node stopped", "its container is removed; the account stays: ql live start carries it on")
        return 0
    console.status(False, f"{args.name} is still finishing a tick", "it stops right after; check with ql live list")
    return 1


def _check(args, settings) -> int:
    gateway = trade.connect(settings)
    try:
        real = gateway.account()
        others = [a for a in gateway.accounts() if a != real.account]
    finally:
        gateway.close()
    console.status(True, f"IB Gateway is reachable: {real.account}", f"{ibkr.HOST}:{ibkr.PORT}, read-only")
    console.fields([("Net liq", f"${real.net_liq:,.0f}"), ("Cash", f"${real.cash:,.0f}"),
                    ("Positions", len(real.holdings)), ("Also here", ", ".join(others) or None)])
    if real.holdings:
        print()
        console.table([("SYMBOL", "<"), ("TYPE", "<"), ("CURRENCY", "<"), ("QUANTITY", ">")],
                      [(h.symbol, h.sec_type, h.currency, f"{h.quantity:,g}") for h in real.holdings])
    return 0


def _try(args, settings) -> int:
    from quantlab.engine.api import resolve_project  # lazy: loads pandas
    d = resolve_project(args.strategy)
    s = paper.PaperStrategy(d.name, d, registry.code_fingerprint(d) or "")
    day = cal.grading_day()
    print(f"Replaying {s.id} from {args.first} to the open of {day} (simulated money, nothing stored)...")
    st, _ = paper.replay(Store(settings.data_root), s, args.first, day)
    days = st["days"]
    if days:
        first, last = days[0], days[-1]
        print(f"{len(days)} trading days: equity {first['equity']:,.2f} -> {last['equity']:,.2f}; "
              f"{len(st['fills'])} fills; {len(last['positions'])} positions at {last['day']}")
    print(f"Orders for the {day} open: {len(st['open_orders'])}")
    for o in st["open_orders"][:20]:
        print(f"  {o['symbol']:<8} {o['quantity']:>+10g}  {o['tag']}")
    return 0
