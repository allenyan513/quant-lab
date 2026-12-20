"""The engine side of paper trading (2026-12-02): a Broker that can start from an account a previous run left, and that
keeps each day's positions. The fill rules stay in brokerage.py, unchanged.

    PaperBroker(ctx)                   the simulated broker of a paper run (run_algorithm(..., paper=True), api.live_run)
    broker.seed(cash, positions, orders, next_id, as_of)
                                       start from an account (with its open orders) instead of set_cash; called right after initialize
    broker.positions()                 what it holds now: [{"symbol", "sid", "quantity", "avg_price", "price"}, ...]
    broker.positions_by_day            {day: positions at that day's close}
    holdings_of(broker)                the same for any Broker (a backtest writes its holdings at the end with it)
    state(engine)                      everything quantlab/live/paper.py needs from one run; written to paper.json in the run directory

How a paper run differs from a backtest (loop.Engine with paper=True):
- The algorithm sees live_mode = True (it behaves as in daily production), but training inside the strategy is allowed.
- On the last day, the one the data does not reach yet (D, the next trading day), only the events before the open run:
  what they order is what fills at D's open. Nothing after the open has happened yet.
- A live run (api.live_run, how paper accounts trade since 2026-12-20) keeps its objects in the strategy's own folder; a
  plain paper run (ql admin paper try) keeps them in its run directory, as a backtest does.
"""
from __future__ import annotations

import math
from datetime import date, datetime

from .brokerage import OPEN_TIME, Broker, Order, OrderStatus, OrderType


class PaperBroker(Broker):
    def __init__(self, ctx, cash: float = 100_000.0):
        super().__init__(ctx, cash)
        self.positions_by_day: dict[date, list[dict]] = {}
        self.dividends_by_day: dict[date, float] = {}         # dividends credited at that day's open (shorts paying: negative)
        self.seeded = False

    def seed(self, cash: float, positions: list[dict], orders: list[dict] | None = None, next_id: int | None = None,
             as_of: date | None = None) -> None:
        """Start from the account a previous segment (or a previous live run) left: cash and [{"sid", "quantity", "avg_price",
        "price"?}, ...]. orders: the orders it left waiting for the next open ([{"order_id", "sid", "quantity", "tag", "placed"}],
        placed before that open), which fill by the usual rules; next_id: where new order ids go on, so ids stay unique.
        as_of: the close the account is at; the next close then charges that night's interest and borrow fees, as an unbroken
        run would (a live run, api.live_run). Without it the first close charges none (a new paper segment, as before)."""
        if self.fills:
            raise RuntimeError("there are fills already; the account can no longer be seeded")
        self.cash = float(cash)
        for p in positions:
            h = self.portfolio[self.ctx.symbol_of(int(p["sid"]))]
            h.quantity, h.average_price = float(p["quantity"]), float(p["avg_price"])
            if p.get("price"):                       # the last accepted close: the bad-close guard goes on across segments
                self._mark[int(p["sid"])] = float(p["price"])
        values = [float(p["quantity"]) * float(p.get("price") or p["avg_price"]) for p in positions]
        self.start_cash = self.cash + sum(values)
        self._side_value = (sum(v for v in values if v > 0), sum(v for v in values if v < 0))   # profit by side counts from here
        for row in orders or []:
            o = Order(int(row["order_id"]), self.ctx.symbol_of(int(row["sid"])), float(row["quantity"]), OrderType.MARKET,
                      datetime.fromisoformat(row["placed"]), row.get("tag") or "")
            self.orders[o.id] = o
            o.reserved = self._estimate(o.symbol, o.quantity)
            self._wait(o)
        self._next_id = max([self._next_id, int(next_id or 0), *(o.id + 1 for o in self.orders.values())])
        if as_of is not None:
            self._last_close = (as_of, self.cash, self.ctx.benchmark_rate(as_of) if self.cash else None)
            self._borrow_per_year = sum(-h.holdings_value * self.borrow_rate_of(h.symbol) for h in self.portfolio.values() if h.quantity < 0)
        self.seeded = True

    def positions(self) -> list[dict]:
        return holdings_of(self)

    def market_close(self, day: date) -> None:
        before = sum(self.dividends_by_day.values())
        super().market_close(day)
        self.positions_by_day[day] = self.positions()
        self.dividends_by_day[day] = self.dividends - before


def holdings_of(broker: Broker) -> list[dict]:
    """What a broker holds now, by symbol: [{"symbol", "sid", "quantity", "avg_price", "price"}]; price is the last accepted close
    (None if it has none). Used by a paper account each night and by a backtest for its holdings at the end (positions.json)."""
    out = []
    for h in sorted((h for h in broker.portfolio.values() if h.invested), key=lambda h: h.symbol.value):
        p = broker.price_of(h.symbol)
        out.append({"symbol": h.symbol.value, "sid": h.symbol.id.sid, "quantity": h.quantity,
                    "avg_price": round(h.average_price, 6), "price": p if math.isfinite(p) else None})
    return out


def _order_row(o) -> dict:
    status = {OrderStatus.FILLED: "filled", OrderStatus.CANCELED: "canceled", OrderStatus.INVALID: "invalid"}.get(o.status, "open")
    return {"order_id": o.id, "symbol": o.symbol.value, "sid": o.symbol.id.sid, "quantity": o.quantity, "tag": o.tag,
            "placed": o.time.isoformat(timespec="minutes"), "status": status,
            "filled_on": o.filled_on.isoformat() if o.filled_on else None,
            "price": o.price if o.status == OrderStatus.FILLED else None,
            "fee": o.fee if o.status == OrderStatus.FILLED else None}


def state(engine) -> dict:
    """One replay, as quantlab/live/paper.py reads it (paper.json in the run directory):
    days      [{"day", "cash", "holdings", "equity", "benchmark", "dividends", "positions": [...]}, ...]  one per trading day replayed
    fills     every fill (trades.csv's rows, delisting liquidations included)
    orders    every order placed, with where it ended up (filled at an open, canceled, invalid, or still open)
    open_orders  the orders waiting for the next open (placed on the last day, before its open, or earlier and not filled yet)
    benchmark_start  the benchmark's total-return price at the close before the first day (None if unknown)
    benchmark_last   its price at the last close in the data (a new account's first night has no trading day yet)
    positions, cash  the account now; start_cash what it started with (set_cash, or the seeded account's value)
    next_order_id    where the next run's order ids go on (PaperBroker.seed)"""
    b: PaperBroker = engine.broker
    days = [d.day for d in b.days]
    last = engine.data_last_day
    want = days or ([last] if last is not None else [])
    bench = engine._benchmark_prices(want) if want else None
    bench_at = {} if bench is None else {t.date(): float(v) for t, v in bench.items() if math.isfinite(v)}
    rows = [{"day": d.day.isoformat(), "cash": d.cash, "holdings": d.holdings, "equity": d.equity,
             "benchmark": bench_at.get(d.day), "dividends": round(b.dividends_by_day.get(d.day, 0.0), 6),
             "positions": b.positions_by_day.get(d.day, [])} for d in b.days]
    first_bench = None
    if bench is not None and days:
        before = [v for t, v in bench_at.items() if t < days[0]]
        first_bench = before[-1] if before else None
    fills = [{"day": f.day.isoformat(), "order_id": f.order_id, "symbol": f.symbol, "sid": f.sid, "quantity": f.quantity,
              "price": f.price, "fee": f.fee, "tag": f.tag} for f in b.fills]
    return {"days": rows, "fills": fills, "orders": [_order_row(o) for o in b.orders.values()], "next_order_id": b._next_id,
            "open_orders": [_order_row(o) for o in b.pending], "benchmark_start": first_bench,
            "positions": b.positions(), "cash": b.cash, "start_cash": b.start_cash, "seeded": b.seeded,
            "benchmark_last": bench_at.get(last) if last is not None else None}


def before_open(at: datetime) -> bool:
    return at.time() < OPEN_TIME
