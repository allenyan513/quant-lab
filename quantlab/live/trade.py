"""The IBKR broker (Allen 2026-12-20; `ql live start <name> --broker ibkr`): a strategy trades an IBKR paper account (DU...)
from this laptop, the way QuantConnect runs a live algorithm on a brokerage.

An "ibkr" node (quantlab/live/node.py) holds a Trader: the simulated one (quantlab/live/paper.py: the strategy stays in memory
and moves one day forward each time the data gains a day), with three differences:

    the account is the broker's   the cash and the positions IBKR has, read each day; set_cash is not used. One IBKR
                                  account trades one strategy
    the open is the broker's      a day's open is not simulated: the orders waiting for it are filled by IBKR's executions
                                  of them (or canceled, when it has none: they were not sent, or not filled), and the account
                                  is then taken as IBKR has it (engine/paper.py PaperBroker.real_open)
    the orders are sent           as soon as a day's orders are written the node sends them to IBKR, as market-on-open orders
                                  for the next open. Nobody is asked (2026-12-21; before, `ql live send` asked first)

    T = the last day of local data;  D = the next trading day
    evening of T: the node reads the account and T's executions, the strategy runs T from its open to its close, then D's
                  events before its open. What they order waits for D's open: written in T's day file, then sent, once.
                  A Gateway that is closed then is tried again at every wake-up until D's open (09:30 ET); after it the
                  orders are not sent any more, and the next evening finds no executions for them
    evening of D: the same, with D's executions

Positions that are not US stocks, and stocks QuantLab's data doesn't have, are left alone (a warning in the day file); the
strategy does not see them.

Files, in <data>/live/<name>/ibkr/ on this laptop only (never uploaded): an account as the simulated broker keeps one
(paper.py: index.json, <account>/<day>.json, node.json, node.log, report.html), each day file with
        "broker": {"account", "net_liq", "cash"}, "warnings": [...]
and
    sent/<D>.json   one per open that orders were sent for, never changed (format 1):
        {"format", "strategy", "account", "broker", "open", "day", "sent_at", "by" ("node"; "hand" before 2026-12-21), "commit",
         "orders": [{"order_id", "symbol", "sid", "quantity", "tag", "conid", "ib_order_id", "status", "error", "note"}],
         "skipped": [{"symbol", "quantity", "why"}]}
    An order IBKR took has a status (PreSubmitted before the open) and no error; "note" is what IBKR remarked on it.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from quantlab.data import calendar as cal
from quantlab.data.portal import DataPortal

from . import ibkr, paper
from .ibkr import LiveError

FORMAT = 1
IBKR = "ibkr"
NY = ZoneInfo("America/New_York")
OPEN = time(9, 30)
BAD = (None, "Cancelled", "ApiCancelled", "Inactive")     # an order IBKR did not take


def connect(settings, send: bool = False):
    """The broker: IB Gateway on this laptop (tests replace this). Read-only unless orders are to be sent (a node's is)."""
    return ibkr.Ibkr.connect(settings.ib_account or "", send=send, host=settings.ib_host)


def ref(strategy: str, open_day: date) -> str:
    """The orderRef of every order sent for one open: IBKR shows which strategy and day sent it, and its executions are
    found again by it."""
    return f"ql:{strategy}:{open_day.isoformat()}"


# -- The account, traded forward --

class Trader(paper.Trader):
    """One strategy's account at IBKR, traded forward in this process: what an "ibkr" node holds."""
    broker = IBKR
    keep = (LiveError,)                               # the Gateway is closed or restarting: the strategy stays in memory

    def __init__(self, settings):
        super().__init__(settings)
        self._broker = None                           # connected when a tick first needs it, closed when the tick ends
        self._now: tuple[dict, dict] | None = None    # the account as the engine takes it, and what the day file says of it
        self._portal = None                           # this tick's view of the data, for symbols

    def tick(self, store, strategy, last, now=None):
        self._now = None
        self._portal = DataPortal(store, cal.next_session(last))      # 00:00 of D: sees through T, nothing after
        try:
            state, detail = super().tick(store, strategy, last, now)
            said = self._send(strategy.id, now)           # what waits for the next open: sent now, or again if it could not be
            return state, detail + (f"; {said}" if said else "")
        finally:
            broker, self._broker, self._portal = self._broker, None, None
            if broker is not None:
                broker.close()

    def _sids(self, symbols) -> dict[str, int]:
        return {str(k): int(v) for k, v in self._portal.sids(sorted(set(symbols)), kind="fmp").to_dict().items()}

    def _connect(self):
        if self._broker is None:
            self._broker = connect(self.settings, send=True)
        return self._broker

    def _account(self, strategy_id: str) -> tuple[dict, dict]:
        """The IBKR account now, once per tick: ({"cash", "positions"} for the engine, {"broker", "warnings"} for the file)."""
        if self._now is None:
            real = self._connect().account()
            check_free(self.root, strategy_id, real.account)
            stocks, warnings = [], []
            for h in real.holdings:
                if h.sec_type != "STK" or h.currency != "USD":
                    warnings.append(f"{h.symbol} ({h.sec_type}, {h.currency}) {h.quantity:g}: not a US stock, left alone")
                else:
                    stocks.append(h)
            known = self._sids(h.symbol for h in stocks)
            positions: dict[int, dict] = {}
            for h in stocks:
                if h.symbol not in known:
                    warnings.append(f"{h.symbol} {h.quantity:g} shares: not in QuantLab's data, left alone")
                    continue
                p = positions.setdefault(known[h.symbol], {"sid": known[h.symbol], "quantity": 0.0, "avg_price": h.avg_cost})
                p["quantity"] += h.quantity
            self._now = ({"cash": real.cash, "positions": list(positions.values())},
                         {"broker": {"account": real.account, "net_liq": real.net_liq, "cash": real.cash}, "warnings": warnings})
        return self._now

    def _first(self, strategy, last):
        """A new account: the IBKR account as it is tonight, after `last`'s close. The strategy starts on it at `last`:
        that day's events run, then the next day's before its open, whose orders are the first to send."""
        account, _ = self._account(strategy.id)
        return last, {**account, "orders": [], "next_order_id": None}

    def _real(self, day):
        account, said = self._account(self.strategy.id)
        was = self._acct.get("broker")
        if was not in (None, said["broker"]["account"]):
            raise LiveError(f"{self.strategy.id}'s live account trades IBKR account {was}; the Gateway is logged in to "
                            f"{said['broker']['account']}", fix=f"log in to IB Gateway with {was}")
        self._acct["broker"] = said["broker"]["account"]
        got = self._connect().fills(day, ref(self.strategy.id, day))
        known = self._sids(f["symbol"] for f in got)
        return {**account, "fills": [{**f, "sid": known[f["symbol"]]} for f in got if f["symbol"] in known]}

    def _more(self, day):
        return self._account(self.strategy.id)[1]

    def _send(self, name: str, now) -> str:
        """Send what waits for the next open, if it was not sent yet and the open has not passed. -> what to say of it.
        Tried at every tick until then, so a Gateway that was closed when the orders were written is not the end of them."""
        w = waiting(self.root, name)
        if w is None or not w["orders"] or w["sent"] is not None:
            return ""
        try:
            record = read_sent(send(self.settings, name, self._connect(), now=now))
        except LiveError as e:
            return f"orders for the {w['open']} open not sent: {e}"
        bad = not_taken(record)
        return (f"sent {len(record['orders'])} orders to {record['broker']} for the {record['open']} open"
                + (f" ({len(bad)} not accepted)" if bad else ""))


def check_free(root: Path, name: str, broker_account: str) -> None:
    """One IBKR account trades one strategy: its cash and positions are that strategy's."""
    for f in sorted((Path(root) / paper.HOME).glob(f"*/{IBKR}/index.json")):
        if f.parent.parent.name == name:
            continue
        for a in json.loads(f.read_text(encoding="utf-8")).get("accounts", []):
            if a.get("status") == "running" and a.get("broker") == broker_account:
                raise LiveError(f"{broker_account} trades {f.parent.parent.name} already: one IBKR account trades one strategy",
                                fix="use another paper account for this strategy")


# -- Sending --

def sent_path(root: Path, name: str, open_day: date) -> Path:
    return Path(root) / paper.home(name, IBKR) / "sent" / f"{open_day.isoformat()}.json"


def waiting(root: Path, name: str) -> dict | None:
    """What the account's last day left for its next open: {"account", "broker", "day", "open", "orders": [...],
    "skipped": [...], "sent": the record's path if they were sent}. None when the strategy has no IBKR account yet.
    orders: whole shares; an order of less than one share is in skipped."""
    acct = paper.running(paper.read_accounts(root, name, IBKR))
    index = paper.read_days(root, name, acct["id"], IBKR) if acct else None
    if not index or not index.get("latest"):
        return None
    day, open_day = date.fromisoformat(index["latest"]), date.fromisoformat(index["next_open"])
    doc = paper.read_day(root, name, acct["id"], day, IBKR)
    orders, skipped = [], []
    for o in doc["open_orders"]:
        q = math.trunc(o["quantity"])
        if q:
            orders.append({"order_id": o["order_id"], "symbol": o["symbol"], "sid": o["sid"], "quantity": q, "tag": o.get("tag") or ""})
        else:
            skipped.append({"symbol": o["symbol"], "quantity": o["quantity"], "why": "less than one share"})
    record = sent_path(root, name, open_day)
    return {"account": acct["id"], "broker": (doc.get("broker") or {}).get("account"), "day": day, "open": open_day,
            "orders": orders, "skipped": skipped, "sent": record if record.is_file() else None}


def check_send(name: str, w: dict | None, now: datetime) -> None:
    """Refuse a send with nothing to send, after the open, or a second one for the same open."""
    if w is None:
        raise LiveError(f"{name} has no IBKR account yet", fix=f"uv run ql live start {name} --broker ibkr")
    if now.astimezone(NY) >= datetime.combine(w["open"], OPEN, NY):
        raise LiveError(f"the {w['open']} open (09:30 ET) has passed: market-on-open orders can't go any more",
                        fix=f"the node writes the next orders once the data has {w['open']}: uv run ql live list")
    if w["sent"] is not None:
        raise LiveError(f"the orders of {name} for the {w['open']} open were sent already",
                        fix=f"see {w['sent']}; IBKR shows them under Orders")


def send(settings, name: str, broker, now: datetime | None = None) -> Path:
    """Send the orders waiting for the next open as market-on-open orders, then write the record (once). -> its path.
    broker: connected to send (connect(settings, send=True)). What the node does after every day it writes (Trader._send)."""
    root = Path(settings.data_root)
    w = waiting(root, name)
    check_send(name, w, now or _now())
    logged_in = broker.account().account
    if w["broker"] and w["broker"] != logged_in:
        raise LiveError(f"{name}'s live account trades IBKR account {w['broker']}; the Gateway is logged in to {logged_in}",
                        fix=f"log in to IB Gateway with {w['broker']}")
    orders, skipped = [], list(w["skipped"])
    conids = broker.resolve(sorted({o["symbol"] for o in w["orders"]}))
    for o in w["orders"]:
        if conids.get(o["symbol"]) is None:
            skipped.append({"symbol": o["symbol"], "quantity": o["quantity"], "why": "IBKR doesn't know this stock"})
        else:
            orders.append({**o, "conid": conids[o["symbol"]]})
    results = broker.place(orders, ref(name, w["open"])) if orders else []
    body = {"format": FORMAT, "strategy": name, "account": w["account"], "broker": logged_in, "open": w["open"].isoformat(),
            "day": w["day"].isoformat(), "sent_at": _now().isoformat(timespec="seconds").replace("+00:00", "Z"), "by": "node",
            "commit": settings.code_version,
            "orders": [{**o, "ib_order_id": r.get("order_id"), "status": r.get("status"), "error": r.get("error"),
                        "note": r.get("note")} for o, r in zip(orders, results, strict=True)],
            "skipped": skipped}
    return _write_once(sent_path(root, name, w["open"]), body)


def read_sent(path: Path) -> dict:
    """A send's record (sent/<D>.json)."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def not_taken(record: dict) -> list[dict]:
    """The orders of a send's record that IBKR did not take: an error, or a status that ends an order."""
    return [o for o in record["orders"] if o["error"] or o["status"] in BAD]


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
