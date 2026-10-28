"""The IBKR paper account through IB Gateway (docs/ib-gateway-research.md).

    with connect() as ib:                     # 127.0.0.1:4002, paper accounts (DU...) only
        ib.summary(); ib.positions(); ib.sessions()
        ib.place(order, ref="reversal_daily:2026-10-27")

Paper only, on purpose: connect() refuses any account that does not start
with DU, and there is no switch to turn that off. A live account would get
its own class and its own command (research doc 4.1).

Every order carries orderRef = "<strategy>:<decision date>": that is how
sync finds the strategy's own fills in an account that also holds other
things, and how submit knows a decision was already sent. Nothing here
retries an order - a failure stops and goes to a person.

The Broker methods are the whole surface qf/live/daily.py uses, so its
tests run on a fake broker without a Gateway.
"""

from __future__ import annotations

import asyncio
import threading
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

HOST = "127.0.0.1"
PORT = 4002                       # IB Gateway paper; 4001 is live and is never used here
CLIENT_ID = 17                    # fixed: the orders this client placed are the ones it can follow
ET = ZoneInfo("America/New_York")
EXCHANGES = {"NYSE", "NASDAQ", "ARCA", "AMEX", "BATS", "IEX"}
_ONE = threading.Lock()           # one connection at a time in this process: they share CLIENT_ID


class NotPaper(RuntimeError):
    """Connected to an account that is not a paper account."""


def ib_symbol(ticker: str) -> str:
    """FMP writes class shares with a dash (BRK-B), IBKR with a space (BRK B)."""
    return ticker.replace("-", " ").replace(".", " ")


def parse_hours(hours: str, tz: str = "US/Eastern") -> list[dict]:
    """ContractDetails.liquidHours ("20261028:0930-20261028:1600;20261029:CLOSED")
    as [{date, open, close}], open / close None on a closed day."""
    zone = ZoneInfo({"US/Eastern": "America/New_York"}.get(tz, tz))
    out = []
    for part in filter(None, hours.split(";")):
        if part.endswith("CLOSED"):
            out.append({"date": pd.Timestamp(part.split(":")[0]), "open": None, "close": None})
            continue
        a, b = part.split("-")
        o = datetime.strptime(a, "%Y%m%d:%H%M").replace(tzinfo=zone)
        c = datetime.strptime(b, "%Y%m%d:%H%M").replace(tzinfo=zone)
        out.append({"date": pd.Timestamp(o.date()), "open": o, "close": c})
    return out


class Broker:
    """What qf/live/daily.py asks of a broker."""

    account: str

    def summary(self) -> dict: ...
    def positions(self) -> dict[str, float]: ...
    def contract(self, ticker: str) -> dict: ...
    def sessions(self) -> list[dict]: ...
    def orders(self, ref_prefix: str) -> list[dict]: ...
    def fills(self, ref_prefix: str) -> list[dict]: ...
    def place(self, order: dict, ref: str, order_type: str) -> dict: ...


class IbkrBroker(Broker):
    def __init__(self, ib) -> None:
        self.ib = ib
        accounts = ib.managedAccounts()
        if not accounts or not all(a.startswith("DU") for a in accounts):
            raise NotPaper(f"不是模拟盘账户: {accounts}（模拟盘账户号以 DU 开头）")
        if len(accounts) != 1:
            raise NotPaper(f"这个用户名下有 {len(accounts)} 个账户 {accounts}：不知道该用哪个")
        self.account = accounts[0]

    def summary(self) -> dict:
        tags = {"NetLiquidation": "net_liquidation", "AvailableFunds": "available_funds",
                "TotalCashValue": "cash", "BuyingPower": "buying_power"}
        out = {"account": self.account}
        for v in self.ib.accountSummary(self.account):
            if v.tag in tags and v.currency == "USD":
                out[tags[v.tag]] = float(v.value)
        return out

    def positions(self) -> dict[str, float]:
        return {p.contract.localSymbol or p.contract.symbol: float(p.position)
                for p in self.ib.positions(self.account) if p.contract.secType == "STK"}

    def contract(self, ticker: str) -> dict:
        from ib_async import Stock
        got = self.ib.qualifyContracts(Stock(ib_symbol(ticker), "SMART", "USD"))
        got = [c for c in got if c is not None and getattr(c, "conId", 0)]
        if len(got) != 1:
            raise LookupError(f"{ticker}: IBKR 找到 {len(got)} 个合约")
        c = got[0]
        if c.primaryExchange not in EXCHANGES:
            raise LookupError(f"{ticker}: 主交易所是 {c.primaryExchange!r}，不是美股主板")
        return {"ticker": ticker, "symbol": c.localSymbol or c.symbol, "con_id": c.conId,
                "exchange": c.primaryExchange}

    def sessions(self) -> list[dict]:
        from ib_async import Stock
        [d] = self.ib.reqContractDetails(Stock("SPY", "SMART", "USD", primaryExchange="ARCA"))
        return parse_hours(d.liquidHours, d.timeZoneId)

    def orders(self, ref_prefix: str) -> list[dict]:
        """This account's OPEN orders whose orderRef starts with the prefix.
        A filled or cancelled order is not here: what it did is in fills().
        (Not reqCompletedOrders: this Gateway never answers it, 2026-10-27.)"""
        out = []
        for t in self.ib.reqAllOpenOrders():
            o = t.order
            if not (o.orderRef or "").startswith(ref_prefix) or (o.account and o.account != self.account):
                continue
            out.append({"order_id": o.orderId, "perm_id": o.permId, "ref": o.orderRef, "con_id": t.contract.conId,
                        "symbol": t.contract.localSymbol or t.contract.symbol, "side": o.action,
                        "shares": float(o.totalQuantity), "type": o.orderType, "status": t.orderStatus.status,
                        "filled": float(t.orderStatus.filled), "avg_price": float(t.orderStatus.avgFillPrice or 0)})
        return out

    def fills(self, ref_prefix: str) -> list[dict]:
        """Executions the Gateway still has (today's, about), with commissions."""
        out = []
        for f in self.ib.reqExecutions():
            e = f.execution
            if not (e.orderRef or "").startswith(ref_prefix) or e.acctNumber != self.account:
                continue
            side = 1 if e.side == "BOT" else -1
            out.append({"exec_id": e.execId, "time": pd.Timestamp(e.time).tz_convert(ET).isoformat(),
                        "ref": e.orderRef, "con_id": f.contract.conId,
                        "symbol": f.contract.localSymbol or f.contract.symbol, "shares": side * float(e.shares),
                        "price": float(e.price), "commission": float(f.commissionReport.commission or 0.0)})
        return out

    def place(self, order: dict, ref: str, order_type: str) -> dict:
        from ib_async import Contract, Order
        o = Order(action=order["side"], totalQuantity=int(order["shares"]), orderType=order_type, tif="DAY",
                  orderRef=ref, account=self.account, transmit=True)
        trade = self.ib.placeOrder(Contract(conId=int(order["con_id"]), exchange="SMART"), o)
        self.ib.sleep(0.3)                        # let the Gateway answer (Submitted / PreSubmitted / an error)
        errors = [e.message for e in trade.log if e.errorCode and e.errorCode not in (399,)]
        return {"order_id": trade.order.orderId, "status": trade.orderStatus.status, "errors": errors}


@contextmanager
def connect(host: str = HOST, port: int = PORT, client_id: int = CLIENT_ID, readonly: bool = False,
            timeout: float = 10):
    """An IbkrBroker on a fresh connection, closed afterwards. Works from any
    thread (the web's): ib_async wants an event loop in the calling thread.
    Another connection of this process open: wait for it (up to a minute)."""
    if not _ONE.acquire(timeout=60):
        raise ConnectionError("IB Gateway 的连接一直被占着（另一个请求还没结束）")
    try:
        with _session(host, port, client_id, readonly, timeout) as broker:
            yield broker
    finally:
        _ONE.release()


@contextmanager
def _session(host, port, client_id, readonly, timeout):
    from ib_async import IB, StartupFetch
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    ib = IB()
    ib.RequestTimeout = 30                  # a request the Gateway never answers fails instead of hanging
    # Everything at connect except completed orders, which this Gateway never answers.
    fetch = StartupFetch.POSITIONS | StartupFetch.ORDERS_OPEN | StartupFetch.ACCOUNT_UPDATES | StartupFetch.EXECUTIONS
    try:
        ib.connect(host, port, clientId=client_id, readonly=readonly, timeout=timeout, fetchFields=fetch)
    except (ConnectionRefusedError, TimeoutError, OSError) as e:
        raise ConnectionError(f"连不上 IB Gateway {host}:{port}（Gateway 开着吗？API 设置里端口对吗？）: {e}") from e
    try:
        yield IbkrBroker(ib)
    finally:
        ib.disconnect()
