"""A broker for ql live's tests (quantlab/live/trade.py): the account, its money and positions written by hand, the orders
it was sent kept in a list, and the executions it reports set by hand. It never connects to anything."""
from __future__ import annotations

from quantlab.live.ibkr import Holding, RealAccount


class FakeBroker:
    def __init__(self, account: str = "DU1234567", net_liq: float = 100_000.0, cash: float = 100_000.0,
                 holdings: list[Holding] | None = None, unknown: tuple[str, ...] = ()):
        self.real = RealAccount(account, net_liq, cash, list(holdings or []))
        self.unknown = set(unknown)             # symbols IBKR "doesn't know": resolve() gives None
        self.sent: list[tuple[dict, str]] = []
        self.executed: dict[tuple, list[dict]] = {}   # (day, ref) -> what fills() gives: [{"symbol", "quantity", "price", "fee"}]
        self.note: str | None = None            # what IBKR remarks on each order it takes (place() gives it as "note")
        self.closed = False

    def accounts(self) -> list[str]:
        return [self.real.account]

    def account(self) -> RealAccount:
        return self.real

    def fills(self, day, ref: str) -> list[dict]:
        return list(self.executed.get((day, ref), []))

    def resolve(self, symbols: list[str]) -> dict[str, int | None]:
        return {s: (None if s in self.unknown else 1000 + i) for i, s in enumerate(symbols)}

    def place(self, orders: list[dict], ref: str) -> list[dict]:
        self.sent += [(o, ref) for o in orders]
        return [{"symbol": o["symbol"], "order_id": i + 1, "status": "PreSubmitted", "error": None, "note": self.note}
                for i, o in enumerate(orders)]

    def close(self) -> None:
        self.closed = True


def stock(symbol: str, quantity: float, sec_type: str = "STK", currency: str = "USD", avg_cost: float = 0.0) -> Holding:
    return Holding(symbol, quantity, sec_type, currency, conid=hash(symbol) % 100_000, avg_cost=avg_cost)
