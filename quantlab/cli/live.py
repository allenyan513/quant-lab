"""ql live: a strategy trades an IBKR paper account (DU...) from this laptop, one background node per strategy
(quantlab/live/trade.py and node.py, 2026-12-20).

    ql live check                        connect to IB Gateway (read-only): the account, its money and positions
    ql live start <name> [--every 10m]   start the node in the background: it keeps the strategy in memory on the IBKR
                                         account, and after each trading day writes the orders for the next open. It sends
                                         nothing; with --send it sends them itself, as market-on-open orders
    ql live send <name>                  show the orders waiting for the next open, ask, then send them (before 09:30 ET)
    ql live list                         every node, its account, and whether the next open's orders are sent
    ql live logs <name> [-n 30]          the node's log
    ql live stop <name>                  stop the node; orders already sent to IBKR stay there

The account is QUANTLAB_IB_ACCOUNT in .env; IB Gateway runs on this laptop, logged in to that paper account.
"""
import argparse
import json
import sys
from collections import Counter

from quantlab.cli import console
from quantlab.cli import paper as paper_cli
from quantlab.cli.common import strategy_name
from quantlab.live import ibkr, node, trade

KIND = trade.KIND


def register(user, admin) -> None:
    u = user.add_parser("live", help="live trading: a background node per strategy trades it on an IBKR paper account (DU...)"
                        ).add_subparsers(dest="live_command", required=True, metavar="<check|start|send|list|logs|stop>")
    u.add_parser("check", help="connect to IB Gateway (read-only): the account, its money and positions").set_defaults(func=_check)
    st = u.add_parser("start", help="start a background node that trades the strategy on the IBKR account; orders wait for `ql live send`",
                      epilog="examples:\n  uv run ql live start rsi_dip\n  uv run ql live start rsi_dip --send",
                      formatter_class=argparse.RawDescriptionHelpFormatter)
    st.add_argument("name", metavar="<name>", help="a strategy under strategies/")
    st.add_argument("--every", default="10m", help="how often the node wakes up to look for a new day (default 10m; e.g. 90s, 1h)")
    st.add_argument("--send", action="store_true", help="the node sends each open's orders itself, without asking")
    st.set_defaults(func=_start)
    sd = u.add_parser("send", help="show the orders waiting for the next open, ask, then send them as market-on-open orders")
    sd.add_argument("name", metavar="<name>")
    sd.set_defaults(func=_send)
    u.add_parser("list", help="every node, its account, and the orders for the next open").set_defaults(func=_list, kind=KIND)
    lg = u.add_parser("logs", help="the last lines of a node's log")
    lg.add_argument("name", metavar="<name>")
    lg.add_argument("-n", type=int, default=30, help="how many lines (default 30)")
    lg.set_defaults(func=paper_cli._logs, kind=KIND)
    sp = u.add_parser("stop", help="stop a node; its account stays, and `ql live start` carries it on")
    sp.add_argument("name", metavar="<name>")
    sp.set_defaults(func=paper_cli._stop, kind=KIND)


def confirm(question: str) -> bool | None:
    """Ask on the terminal; None when there is no terminal to ask on (tests replace this)."""
    if not sys.stdin.isatty():
        return None
    try:
        return input(question).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def _check(args, settings) -> int:
    broker = trade.connect(settings)
    try:
        real = broker.account()
        others = [a for a in broker.accounts() if a != real.account]
    finally:
        broker.close()
    console.status(True, f"IB Gateway is reachable: {real.account}", f"{ibkr.HOST}:{ibkr.PORT}, read-only")
    console.fields([("Net liq", f"${real.net_liq:,.0f}"), ("Cash", f"${real.cash:,.0f}"),
                    ("Positions", len(real.holdings)), ("Also here", ", ".join(others) or None)])
    if real.holdings:
        print()
        console.table([("SYMBOL", "<"), ("TYPE", "<"), ("CURRENCY", "<"), ("QUANTITY", ">")],
                      [(h.symbol, h.sec_type, h.currency, f"{h.quantity:,g}") for h in real.holdings])
    return 0


def _start(args, settings) -> int:
    try:
        every = node.parse_every(args.every)
    except ValueError as e:
        console.status(False, f"--every {args.every}: {e}")
        return 2
    name = strategy_name(args.name)
    if node.status(settings, name, kind=KIND) == node.RUNNING:
        console.status(True, f"{name} has a live node running already", f"process {node.read_state(settings, name, KIND).get('pid')}")
        console.steps([("See it:", "uv run ql live list"), ("Its log:", f"uv run ql live logs {name}")])
        return 0
    broker = trade.connect(settings)                  # before any node: the Gateway is there, the account is a paper one
    try:
        real = broker.account()
        trade.check_free(settings.data_root, name, real.account)
    finally:
        broker.close()
    if args.send:
        answer = confirm(f"The node will send {name}'s orders to {real.account} before every open, without asking. Start it? [y/N] ")
        if answer is None:
            console.status(False, "--send asks before it starts: run it in a terminal")
            return 2
        if not answer:
            console.status(False, "Nothing started")
            return 1
    print(f"Starting the {name} live node on {real.account} (net liq ${real.net_liq:,.0f}) and trading up to today's data ...")
    node.folder(settings, name, KIND).mkdir(parents=True, exist_ok=True)
    pid = node.spawn(settings, name, every, kind=KIND, send=args.send)
    first = node.first_result(settings, name, kind=KIND)
    if first is not None and first["state"] == "failed" and node.read_state(settings, name, KIND).get("failed"):
        console.status(False, f"{name} could not trade: the node stopped", first["detail"])
        console.steps([("The whole error:", f"uv run ql live logs {name}"), ("Check it runs:", f"uv run ql backtest {name}")])
        return 1
    if first is None and node.status(settings, name, kind=KIND) != node.RUNNING:
        console.status(False, f"The {name} live node stopped before its first tick", "its log says why")
        console.steps([("Its log:", f"uv run ql live logs {name}")])
        return 1
    first = first or {"detail": "still on its first tick (a long warm-up or training): it goes on in the background"}
    d = node.folder(settings, name, KIND)
    console.status(True, f"Live node started for {name}", f"process {pid}, every {args.every}, " +
                   ("sends the orders itself" if args.send else "orders wait for ql live send"))
    console.fields([("Now", first["detail"]), ("Last day", first.get("latest") or "-")])
    w = trade.waiting(settings.data_root, name)
    if w is not None:
        _show(name, w)
    console.steps([*([] if args.send else [("Send the orders (before 09:30 ET):", f"uv run ql live send {name}")]),
                   ("Every node:", "uv run ql live list"), ("Its log:", f"uv run ql live logs {name}"),
                   ("Stop it:", f"uv run ql live stop {name}")])
    console.fields([("Folder", console.rel(d, folder=True)), ("Report", console.rel(d / "report.html"))])
    return 0


def _show(name: str, w: dict) -> None:
    state = f"sent ({console.rel(w['sent'])})" if w["sent"] else "not sent"
    console.status(True, f"{name}: {len(w['orders'])} orders for the {w['open']} open", f"{w['broker'] or '-'}, {state}")
    if w["orders"]:
        print()
        console.table([("ACTION", "<"), ("SYMBOL", "<"), ("SHARES", ">"), ("TAG", "<")],
                      [("BUY" if o["quantity"] > 0 else "SELL", o["symbol"], f"{abs(o['quantity']):,g}", o["tag"] or "-")
                       for o in w["orders"]])
    if w["skipped"]:
        console.lines("Left out", [f"{s['symbol']} {s['quantity']:+,g}: {s['why']}" for s in w["skipped"]])


def _send(args, settings) -> int:
    name = strategy_name(args.name)
    w = trade.waiting(settings.data_root, name)
    trade.check_send(name, w, trade._now())           # before asking: an open that has passed, a second send
    _show(name, w)
    if not w["orders"]:
        console.status(True, "Nothing to send")
        return 0
    answer = confirm(f"\nSend {len(w['orders'])} market-on-open orders to {w['broker']} for the {w['open']} open? [y/N] ")
    if answer is None:
        console.status(False, "ql live send asks before sending: run it in a terminal")
        return 2
    if not answer:
        console.status(False, "Nothing sent")
        return 1
    broker = trade.connect(settings, send=True)
    try:
        path = trade.send(settings, name, broker)
    finally:
        broker.close()
    record = json.loads(path.read_text(encoding="utf-8"))
    bad = trade.not_taken(record)
    console.status(not bad, f"Sent {len(record['orders'])} orders to {record['broker']} for the {record['open']} open",
                   f"{len(bad)} not accepted" if bad else "")
    print()
    console.table([("SYMBOL", "<"), ("SHARES", ">"), ("ORDER", ">"), ("STATUS", "<")] + ([("ERROR", "<")] if bad else []),
                  [(o["symbol"], f"{o['quantity']:+,g}", o["ib_order_id"] or "-", o["status"] or "-")
                   + ((" ".join((o["error"] or "-").split()),) if bad else ()) for o in record["orders"]])
    notes = Counter(o["note"].strip().splitlines()[-1].strip() for o in record["orders"] if o.get("note"))
    if notes:                                         # IBKR's remarks on orders it took, each kind once (their last line)
        console.lines("IBKR says", [f"{n} orders: {text}" for text, n in notes.items()])
    if record["skipped"]:
        console.lines("Left out", [f"{s['symbol']} {s['quantity']:+,g}: {s['why']}" for s in record["skipped"]])
    console.fields([("Record", console.rel(path))])
    return 1 if bad else 0


def _list(args, settings) -> int:
    def orders(name: str) -> str:
        w = trade.waiting(settings.data_root, name)
        if w is None or not w["orders"]:
            return "-"
        return f"{len(w['orders'])} for {w['open']}: " + ("sent" if w["sent"] else "not sent")
    return paper_cli._nodes(args, settings, extra=("NEXT OPEN", orders))
