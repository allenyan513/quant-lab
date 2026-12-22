"""The IBKR side of `ql live` (quantlab/live/trade.py): IB Gateway on this laptop, through ib_async (Allen 2026-12-20).

    broker = Ibkr.connect(account, send=False)   read-only unless orders are to be sent; refuses an account that is not a
                                                 paper account (DU...) or not logged in to this Gateway
    broker.account()                             net liquidation, cash, positions (with their average cost)
    broker.fills(day, ref)                       that day's executions of the orders sent with orderRef `ref`
    broker.resolve(symbols)                      FMP symbol -> IBKR conId (None when IBKR doesn't know it)
    broker.place(orders, ref)                    market-on-open orders (time in force OPG), each with orderRef `ref`
    broker.close()

A connection is made for one use and closed: the Gateway restarts every day, and nothing here has to survive that.

Only the lines that call ib_async live here; what they return is turned into plain values by the small functions below
(tested on hand-made objects: no Gateway in tests or CI). Tests use quantlab/testing/live.py's FakeBroker instead.

The Gateway is opened by hand (it restarts daily and asks for a 2FA on the phone weekly). The address is fixed: this laptop,
the Gateway's paper port. ib_async is a QuantLab dependency, imported inside the methods: `ql` loads every command at start,
ib_async takes 0.1 s and brings asyncio and eventkit with it, and only `ql live` needs it.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from quantlab.core.errors import QuantLabError

HOST = "127.0.0.1"            # the Gateway runs on this laptop: ql live never talks to another machine (a node's container
                              # reaches the same laptop under another name: settings.ib_host)
PORT = 4002                   # IB Gateway's paper-trading port (4001 is real money: never used)
CLIENT_ID = 17                # any number no other program connected to the Gateway uses
TIMEOUT = 10                  # seconds: a request with no answer raises instead of hanging


class LiveError(QuantLabError):
    """ql live can't go on now: no Gateway, a wrong account, an open that has passed, a second send for the same open.
    Nothing of the strategy's: a node keeps it in memory and tries again."""


@dataclass(frozen=True)
class Holding:
    symbol: str               # FMP spelling (BRK-B), see from_ibkr
    quantity: float
    sec_type: str             # STK for stocks; anything else is left alone
    currency: str
    conid: int
    avg_cost: float = 0.0     # per share, as IBKR keeps it (commissions included)


@dataclass(frozen=True)
class RealAccount:
    account: str
    net_liq: float
    cash: float
    holdings: list[Holding]


def is_paper(account: str) -> bool:
    return account.startswith("DU")


def to_ibkr(symbol: str) -> str:
    """FMP writes share classes with a dash (BRK-B), IBKR with a space (BRK B)."""
    return symbol.replace("-", " ")


def from_ibkr(symbol: str) -> str:
    return symbol.replace(" ", "-")


def holdings(positions, account: str) -> list[Holding]:
    """ib_async Position objects (account, contract, position, avgCost) -> Holding, this account only, zero lines dropped."""
    return [Holding(from_ibkr(p.contract.symbol), float(p.position), p.contract.secType, p.contract.currency, p.contract.conId,
                    float(p.avgCost or 0.0))
            for p in positions if p.account == account and p.position]


def executions(fills, account: str, ref: str) -> list[dict]:
    """ib_async Fill objects (contract, execution, commissionReport) -> [{"symbol", "quantity" (signed: bought > 0),
    "price", "fee"}], only this account's stock executions of orders sent with orderRef `ref`."""
    out = []
    for f in fills:
        e = f.execution
        if e.acctNumber != account or e.orderRef != ref or f.contract.secType != "STK" or not e.shares:
            continue
        fee = getattr(f.commissionReport, "commissionAndFees", None)
        out.append({"symbol": from_ibkr(f.contract.symbol), "quantity": float(e.shares) * (1 if e.side == "BOT" else -1),
                    "price": float(e.price), "fee": float(fee or 0.0)})
    return out


def money(summary, account: str) -> tuple[float, float]:
    """ib_async AccountValue rows -> (net liquidation, cash) in USD. Raises when either is missing."""
    rows = {v.tag: float(v.value) for v in summary
            if v.account == account and v.currency in ("USD", "BASE") and v.tag in ("NetLiquidation", "TotalCashValue")}
    if "NetLiquidation" not in rows or "TotalCashValue" not in rows:
        raise LiveError(f"IBKR sent no net liquidation or cash for {account}")
    return rows["NetLiquidation"], rows["TotalCashValue"]


def said(log) -> dict:
    """What IBKR said of an order it was sent (ib_async's trade log) -> {"error", "note"}, each a text or None. ib_async marks
    every message "Error ..." or "Warning ...": an error means IBKR did not take the order, a warning comes with an order it
    took (399 before the open: "your order will not be placed at the exchange until 09:30")."""
    messages = [e.message for e in log if e.errorCode]
    notes = [m for m in messages if m.startswith("Warning")]
    return {"error": "; ".join(m for m in messages if m not in notes) or None, "note": "; ".join(notes) or None}


def check_account(account: str, logged_in: list[str]) -> None:
    """The guard after every connection: a paper account (DU...), logged in to this Gateway."""
    if not account:
        raise LiveError("no IBKR account set", fix="add QUANTLAB_IB_ACCOUNT=DU... (your paper account) to .env")
    if not is_paper(account):
        raise LiveError(f"{account} is not an IBKR paper account (DU...): ql live trades paper accounts only")
    if account not in logged_in:
        raise LiveError(f"{account} is not logged in to this Gateway (it has {', '.join(logged_in) or 'none'})",
                        fix="log in to IB Gateway with the paper account, or fix QUANTLAB_IB_ACCOUNT in .env")


class Ibkr:
    def __init__(self, ib, account: str):
        self.ib = ib
        self.name = account

    @classmethod
    def connect(cls, account: str, send: bool = False, host: str = HOST) -> Ibkr:
        """Connect to the Gateway on this laptop. send=False connects read-only: ib_async then sends no order request."""
        from ib_async import IB, StartupFetch  # lazy: brings asyncio and eventkit (module docstring)
        if not account or not is_paper(account):   # before connecting at all
            check_account(account, [])
        logging.getLogger("ib_async").setLevel(logging.CRITICAL)   # its own messages repeat what LiveError says
        ib = IB()
        ib.RequestTimeout = TIMEOUT
        try:
            ib.connect(host, PORT, clientId=CLIENT_ID, timeout=TIMEOUT, readonly=not send, account=account,
                       raiseSyncErrors=True, fetchFields=StartupFetch.POSITIONS)
        except (OSError, TimeoutError, ConnectionError) as e:
            raise LiveError(f"can't reach IB Gateway at {host}:{PORT} ({e.__class__.__name__})",
                            fix="open IB Gateway, log in to the paper account, and tick Configure > API > Enable ActiveX and "
                                "Socket Clients (port 4002)") from e
        try:
            check_account(account, list(ib.managedAccounts()))
        except LiveError:
            ib.disconnect()
            raise
        return cls(ib, account)

    def accounts(self) -> list[str]:
        return list(self.ib.managedAccounts())

    def account(self) -> RealAccount:
        net_liq, cash = money(self.ib.accountSummary(self.name), self.name)
        return RealAccount(self.name, net_liq, cash, holdings(self.ib.positions(self.name), self.name))

    def fills(self, day: date, ref: str) -> list[dict]:
        """`day`'s executions of the orders sent with orderRef `ref` (executions() above). IBKR keeps a few days of them."""
        from ib_async import ExecutionFilter  # lazy: as connect()
        got = self.ib.reqExecutions(ExecutionFilter(acctCode=self.name, specificDates=[int(day.strftime("%Y%m%d"))]))
        return executions(got, self.name, ref)

    def resolve(self, symbols: list[str]) -> dict[str, int | None]:
        from ib_async import Stock  # lazy: as connect()
        found = self.ib.qualifyContracts(*[Stock(to_ibkr(s), "SMART", "USD") for s in symbols]) if symbols else []
        return {s: (c.conId if c is not None else None) for s, c in zip(symbols, found, strict=True)}

    def place(self, orders: list[dict], ref: str) -> list[dict]:
        """Send each order ({"symbol", "conid", "quantity"}: signed, > 0 buys) as market-on-open, by conId. Returns
        {"symbol", "order_id", "status", "error", "note"} per order, as IBKR reports it a moment after sending."""
        from ib_async import Contract, MarketOnOpenOrder  # lazy: as connect()
        trades = []
        for o in orders:
            contract = Contract(conId=o["conid"], exchange="SMART")
            order = MarketOnOpenOrder("BUY" if o["quantity"] > 0 else "SELL", abs(o["quantity"]), account=self.name,
                                      orderRef=ref)
            trades.append((o["symbol"], self.ib.placeOrder(contract, order)))
        self.ib.sleep(2)                          # let IBKR answer: Submitted / PreSubmitted, or an error
        return [{"symbol": s, "order_id": t.order.orderId, "status": t.orderStatus.status, **said(t.log)} for s, t in trades]

    def close(self) -> None:
        self.ib.disconnect()
