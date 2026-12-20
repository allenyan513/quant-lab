"""ql live: trade a strategy on an IBKR paper account (DU...), by hand, on this laptop (quantlab/live/trade.py, 2026-12-20).

    ql live check                   connect to IB Gateway (read-only): the account, its money and positions
    ql live run <name>              the orders the next open needs, copied from the strategy's paper account; nothing is sent
    ql live run <name> --send       the same, then asks, then sends them as market-on-open orders (before 09:30 ET)

The account is QUANTLAB_IB_ACCOUNT in .env; IB Gateway runs on this laptop, logged in to that paper account.
"""
import json
import sys

from quantlab.cli import console
from quantlab.cli.common import strategy_name
from quantlab.data.store import Store
from quantlab.live import ibkr, trade


def register(user, admin) -> None:
    u = user.add_parser("live", help="trade a paper-trading strategy on an IBKR paper account (DU...), by hand"
                        ).add_subparsers(dest="live_command", required=True, metavar="<check|run>")
    u.add_parser("check", help="connect to IB Gateway (read-only): the account, its money and positions").set_defaults(func=_check)
    r = u.add_parser("run", help="the orders the next open needs on the IBKR account; --send sends them",
                     epilog="examples:\n  uv run ql live run rsi_dip\n  uv run ql live run rsi_dip --send",
                     formatter_class=__import__("argparse").RawDescriptionHelpFormatter)
    r.add_argument("name", metavar="<name>", help="a strategy under strategies/, paper trading (ql paper start)")
    r.add_argument("--send", action="store_true", help="after showing the orders, ask, then send them as market-on-open")
    r.set_defaults(func=_run)


def connect(settings, send: bool = False):
    """The broker: IB Gateway on this laptop (tests replace this)."""
    return ibkr.Ibkr.connect(settings.ib_account or "", send=send)


def _check(args, settings) -> int:
    broker = connect(settings)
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


def confirm(question: str) -> bool | None:
    """Ask on the terminal; None when there is no terminal to ask on (tests replace this)."""
    if not sys.stdin.isatty():
        return None
    try:
        return input(question).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def _run(args, settings) -> int:
    name = strategy_name(args.name)
    broker = connect(settings, send=args.send)
    try:
        plan = trade.make_plan(settings, Store(settings.data_root), name, broker)
        _show(plan)
        if not args.send:
            console.steps([("Send them (before 09:30 ET):", f"uv run ql live run {name} --send")])
            return 0
        if not plan.orders:
            console.status(True, "Nothing to send")
            return 0
        answer = confirm(f"\nSend {len(plan.orders)} orders to {plan.account} for the {plan.open} open? [y/N] ")
        if answer is None:
            console.status(False, "--send asks before sending: run it in a terminal")
            return 2
        if not answer:
            console.status(False, "Nothing sent")
            return 1
        path = trade.send(settings, plan, broker)
    finally:
        broker.close()
    sent = json.loads(path.read_text(encoding="utf-8"))["orders"]
    bad = [o for o in sent if o["error"] or o["status"] in (None, "Cancelled", "ApiCancelled", "Inactive")]
    console.status(not bad, f"Sent {len(sent)} orders to {plan.account} for the {plan.open} open",
                   f"{len(bad)} not accepted" if bad else "")
    print()
    console.table([("SYMBOL", "<"), ("SHARES", ">"), ("ORDER", ">"), ("STATUS", "<"), ("ERROR", "<")],
                  [(o["symbol"], f"{o['quantity']:+,g}", o["order_id"] or "-", o["status"] or "-", o["error"] or "-")
                   for o in sent])
    console.fields([("Record", console.rel(path))])
    return 1 if bad else 0


def _show(plan) -> None:
    console.status(True, f"{plan.strategy}: {len(plan.orders)} orders for the {plan.open} open", "(not sent)")
    console.fields([("Account", f"{plan.account}   net liq ${plan.real.net_liq:,.0f}   cash ${plan.real.cash:,.0f}"),
                    ("Follows", (f"paper account {plan.paper['account']}, day {plan.paper['day']} "
                                 f"(equity ${plan.paper['equity']:,.0f})"))])
    if plan.orders:
        print()
        console.table([("ACTION", "<"), ("SYMBOL", "<"), ("SHARES", ">"), ("REF PRICE", ">"), ("VALUE", ">"), ("WHY", "<")],
                      [("BUY" if o["quantity"] > 0 else "SELL", o["symbol"], f"{abs(o['quantity']):,g}",
                        f"{o['ref_price']:,.2f}", f"{o['value']:,.0f}", o["why"]) for o in plan.orders])
    if plan.skipped:
        console.lines("Left alone", [f"{s['symbol']} {s['quantity']:+,g}: {s['why']}" for s in plan.skipped])
    if plan.warnings:
        console.lines("Warnings", plan.warnings)
