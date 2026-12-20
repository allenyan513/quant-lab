"""ql live (Allen 2026-12-20): trade a strategy on an IBKR paper account (DU...), by hand, on this laptop.

The strategy must be paper trading (`ql paper start <name>`, quantlab/live/paper.py): its paper account says what to hold,
and live copies those weights onto the IBKR account, scaled to the account's real net liquidation. So nothing runs the
strategy a second time, and paper and live compare directly.

    plan = make_plan(settings, store, name, broker)    what the next open needs: target shares - shares held at IBKR
    path = send(settings, plan, broker)                market-on-open orders for that open; a record written once

    T = the last day of local data;  D = the next trading day (the open the orders are for)

    paper account, day T: positions + orders waiting for D's open  ->  weight per stock (at T's close, of paper's equity)
    target shares = trunc(weight * net liq * (1 - CASH_BUFFER) / T's close)
    order = target - held, unless the stock stays held and the order is under MIN_TRADE of net liq (exits always go)

Guards: a paper account (DU...) logged in to the Gateway on this laptop (ibkr.py); paper's latest day must be T and its next
open D; sending only before D's open, once per strategy and day, and one IBKR account trades one strategy.
Stocks the account holds that the strategy doesn't are sold (the account belongs to the strategy); positions that are not US
stocks, and stocks QuantLab doesn't know, are left alone with a warning.

Files, in <data>/live/<name>/ on this laptop only (never uploaded, like data/paper/):
    <D>.json   one per open that orders were sent for, never changed (format 1):
        {"format", "strategy", "account", "open", "sent_at", "commit", "data_version",
         "paper": {"account", "day", "equity"}, "real": {"net_liq", "cash", "holdings": [...]},
         "orders": [{"symbol", "sid", "conid", "quantity", "ref_price", "value", "why", "order_id", "status", "error"}],
         "skipped": [{"symbol", "quantity", "why"}], "warnings": [...]}
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from quantlab.data import calendar as cal
from quantlab.data.portal import DataPortal
from quantlab.data.store import updated_through

from . import paper
from .ibkr import LiveError, RealAccount

FORMAT = 1
PREFIX = "live"
CASH_BUFFER = 0.01            # targets use 99% of net liq, so an open above T's close can't push cash below zero
MIN_TRADE = 0.005             # a stock that stays held is left alone when the order is under 0.5% of net liq: no daily dust
NY = ZoneInfo("America/New_York")
OPEN = time(9, 30)


@dataclass
class Plan:
    strategy: str
    account: str
    last_close: date          # T
    open: date                # D
    paper: dict               # {"account", "day", "equity", "data_version"}
    real: RealAccount
    orders: list[dict] = field(default_factory=list)      # {"symbol", "sid", "quantity" (signed), "ref_price", "value", "why", "conid"}
    skipped: list[dict] = field(default_factory=list)     # {"symbol", "quantity", "why"}
    warnings: list[str] = field(default_factory=list)


# -- From the paper account --

def paper_day(root: Path, name: str, last_close: date, next_open: date) -> tuple[str, dict]:
    """The paper account's day T, refusing a paper account that isn't running or hasn't traded T yet."""
    acct = paper.running(paper.read_accounts(root, name))
    if acct is None:
        raise LiveError(f"{name} has no running paper account: live copies what paper holds",
                        fix=f"uv run ql paper start {name}")
    index = paper.read_days(root, name, acct["id"]) or {}
    latest, nxt = index.get("latest"), index.get("next_open")
    if latest != last_close.isoformat() or nxt != next_open.isoformat():
        raise LiveError(f"{name}'s paper account is at {latest or 'no day'} (next open {nxt or '-'}), the data at {last_close} "
                        f"(next open {next_open}): paper must trade {last_close} first",
                        fix=f"wait for the paper node, or run uv run ql paper start {name}")
    return acct["id"], paper.read_day(root, name, acct["id"], last_close)


def target_quantities(day: dict) -> dict[int, float]:
    """Positions after T's close + orders waiting for the next open = what paper holds after D's open."""
    qty = {p["sid"]: p["quantity"] for p in day["positions"]}
    for o in day["orders_next"]:
        if o.get("status", "open") == "open":
            qty[o["sid"]] = qty.get(o["sid"], 0) + o["quantity"]
    return {sid: q for sid, q in qty.items() if q}


# -- The orders (no network, no files) --

def orders(weights: dict[int, float], closes: dict[int, float], symbols: dict[int, str], held: dict[int, float],
           net_liq: float) -> tuple[list[dict], list[dict]]:
    """(orders, skipped). weights: sid -> share of net liq; held: sid -> shares at IBKR (US stocks matched to a sid);
    closes and symbols cover every sid of both."""
    budget = net_liq * (1 - CASH_BUFFER)
    target = {sid: math.trunc(w * budget / closes[sid]) for sid, w in weights.items()}
    out, skipped = [], []
    for sid in sorted(target.keys() | held.keys(), key=lambda s: symbols[s]):
        want, have = target.get(sid, 0), held.get(sid, 0)
        delta = want - have
        if not delta:
            continue
        value = abs(delta) * closes[sid]
        if want and have and value < MIN_TRADE * net_liq:
            skipped.append({"symbol": symbols[sid], "quantity": delta, "why": f"under {MIN_TRADE:.1%} of net liq"})
            continue
        why = "new" if not have else "exit" if not want else "add" if abs(want) > abs(have) else "trim"
        out.append({"symbol": symbols[sid], "sid": sid, "quantity": delta, "ref_price": closes[sid],
                    "value": round(value, 2), "why": why})
    return out, skipped


def make_plan(settings, store, name: str, broker) -> Plan:
    """What the next open needs on the IBKR account. broker: ibkr.Ibkr (or testing/live.FakeBroker)."""
    last_close = updated_through(store)
    if last_close is None:
        raise LiveError("no data yet", fix="uv run ql data update")
    next_open = cal.next_session(last_close)
    acct_id, day = paper_day(Path(settings.data_root), name, last_close, next_open)
    quantities = target_quantities(day)

    real = broker.account()
    portal = DataPortal(store, next_open)                 # 00:00 of D: sees through T, nothing after
    warnings = []
    stocks = []
    for h in real.holdings:
        if h.sec_type != "STK" or h.currency != "USD":
            warnings.append(f"{h.symbol} ({h.sec_type}, {h.currency}) {h.quantity:g}: not a US stock, left alone")
        else:
            stocks.append(h)
    known = portal.sids([h.symbol for h in stocks], kind="fmp").to_dict()
    held = {}
    for h in stocks:
        if h.symbol in known:
            held[int(known[h.symbol])] = held.get(int(known[h.symbol]), 0) + h.quantity
        else:
            warnings.append(f"{h.symbol} {h.quantity:g} shares: not in QuantLab's data, left alone")

    sids = sorted(set(quantities) | set(held))
    px = portal.prices_on(sids, last_close, ("close",))["close"]
    closes = {int(s): float(c) for (s, _), c in px.items() if c == c}
    symbols = {int(s): sym for s, sym in portal.symbols(sids, kind="fmp").items() if isinstance(sym, str)}
    for sid in sids:
        if sid not in closes or sid not in symbols:
            warnings.append(f"sid {sid}: no close on {last_close} or no symbol, left alone")
            quantities.pop(sid, None)
            held.pop(sid, None)
    weights = {sid: q * closes[sid] / day["equity"] for sid, q in quantities.items()}

    plan_orders, skipped = orders(weights, closes, symbols, held, real.net_liq)
    conids = broker.resolve([o["symbol"] for o in plan_orders])
    for o in list(plan_orders):
        o["conid"] = conids.get(o["symbol"])
        if o["conid"] is None:
            plan_orders.remove(o)
            warnings.append(f"{o['symbol']}: IBKR doesn't know this stock, not ordered ({o['quantity']:+g})")
    return Plan(name, real.account, last_close, next_open,
                {"account": acct_id, "day": last_close.isoformat(), "equity": day["equity"],
                 "data_version": day.get("data_version")},
                real, plan_orders, skipped, warnings)


# -- Sending --

def record_path(root: Path, name: str, d: date) -> Path:
    return Path(root) / PREFIX / name / f"{d.isoformat()}.json"


def sent_days(root: Path, name: str) -> list[date]:
    return sorted(date.fromisoformat(p.stem) for p in (Path(root) / PREFIX / name).glob("*.json"))


def check_send(root: Path, plan: Plan, now: datetime) -> None:
    """Refuse a send after D's open, a second one for D, or an IBKR account another strategy has traded."""
    if now.astimezone(NY) >= datetime.combine(plan.open, OPEN, NY):
        raise LiveError(f"{plan.open}'s open (09:30 ET) has passed: market-on-open orders can't go any more",
                        fix=f"send before 09:30 ET on {cal.next_session(plan.open)} (after that night's data and paper day)")
    if record_path(root, plan.strategy, plan.open).is_file():
        raise LiveError(f"orders for {plan.strategy} at the {plan.open} open were sent already",
                        fix=f"see {record_path(root, plan.strategy, plan.open)}; IBKR shows them under Orders")
    for other in sorted((Path(root) / PREFIX).glob("*/*.json")):
        if other.parent.name != plan.strategy and json.loads(other.read_text(encoding="utf-8")).get("account") == plan.account:
            raise LiveError(f"{plan.account} trades {other.parent.name} already: one IBKR account trades one strategy",
                            fix="use another paper account for this strategy")


def send(settings, plan: Plan, broker, now: datetime | None = None) -> Path:
    """Send the plan's orders as market-on-open, then write the record (once). Returns the record's path."""
    root = Path(settings.data_root)
    check_send(root, plan, now or _now())
    ref = f"ql:{plan.strategy}:{plan.open.isoformat()}"           # orderRef: IBKR shows which strategy and day sent it
    results = {r["symbol"]: r for r in broker.place(plan.orders, ref)} if plan.orders else {}
    body = {
        "format": FORMAT, "strategy": plan.strategy, "account": plan.account, "open": plan.open.isoformat(),
        "sent_at": _now().isoformat(timespec="seconds").replace("+00:00", "Z"),
        "commit": settings.code_version, "data_version": plan.paper.get("data_version"),
        "paper": {k: plan.paper[k] for k in ("account", "day", "equity")},
        "real": {"net_liq": plan.real.net_liq, "cash": plan.real.cash, "holdings": [asdict(h) for h in plan.real.holdings]},
        "orders": [{**o, **{k: results.get(o["symbol"], {}).get(k) for k in ("order_id", "status", "error")}}
                   for o in plan.orders],
        "skipped": plan.skipped, "warnings": plan.warnings,
    }
    return _write_once(record_path(root, plan.strategy, plan.open), body)


def _now() -> datetime:
    return datetime.now(UTC)


def _write_once(path: Path, body: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f, indent=1)
        os.link(tmp, path)                # fails if the file exists: a record is never overwritten
    finally:
        os.unlink(tmp)
    return path
