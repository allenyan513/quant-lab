"""The engine side of paper trading (2026-12-02): a Broker that can start from an account a previous segment left, and that
keeps each day's positions, so one replay can rebuild every stored day. The fill rules stay in brokerage.py, unchanged.

    PaperBroker(ctx)                   the simulated broker of a paper run (run_algorithm(..., paper=True))
    broker.seed(cash, positions)       start from a previous segment's account instead of set_cash; called right after initialize
    broker.real_open(day, real)        `day`'s open happened at a real broker (ql live): its fills and its account are taken
                                       as they are, nothing is simulated
    broker.positions()                 what it holds now: [{"symbol", "sid", "quantity", "avg_price", "price"}, ...]
    broker.positions_by_day            {day: positions at that day's close}
    holdings_of(broker)                the same for any Broker (a backtest writes its holdings at the end with it)
    state(engine)                      everything quantlab/live/paper.py needs from one replay; written to paper.json in the run directory

How a paper run differs from a backtest (loop.Engine with paper=True):
- The algorithm sees live_mode = True (it behaves as in daily production), but training inside the strategy is allowed: the
  replay retrains as a backtest would.
- On the last day, the one the data does not reach yet (D, the next trading day), only the events before the open run:
  what they order is what fills at D's open. Nothing after the open has happened yet.
- Objects the algorithm saves stay in the run's own directory, as in a backtest: each night replays from scratch.
"""
from __future__ import annotations

import math
from datetime import date, datetime

from .brokerage import OPEN_TIME, Broker, Fill, Order, OrderStatus, OrderType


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

    def real_open(self, day: date, real: dict) -> None:
        """`day`'s open happened at a real broker (ql live): nothing is simulated. real: the account as the broker has it
        now and its executions at that open: {"cash", "positions": [{"sid", "quantity", "avg_price"}],
        "fills": [{"sid", "quantity" (signed), "price", "fee"}]}.
        An order waiting for this open is filled by the executions of its stock (in part, if they are fewer), at their
        average price and fee; one with none is canceled (it was not sent, or the broker did not fill it). Then the account
        is the broker's: its cash and its positions, whatever the reason they differ (dividends and interest it paid, a
        split, a trade made elsewhere), and the close ahead charges no interest of its own."""
        self._close = {}
        held = sorted(h.symbol.id.sid for h in self.portfolio.values() if h.invested and h.symbol.id.sid is not None)
        if held:                                      # the last accepted closes follow a split, as at a simulated open
            for r in self.ctx.market_portal(day).rows_on("splits", day, held, ["sid", "ratio"]).itertuples():
                for ref in (self._mark, self._kept):
                    if r.ratio and r.ratio > 0 and int(r.sid) in ref:
                        ref[int(r.sid)] /= float(r.ratio)
        got: dict[int, list[float]] = {}              # sid -> [shares left to hand out, all shares, their value, their fees]
        for f in real.get("fills") or []:
            g = got.setdefault(int(f["sid"]), [0.0, 0.0, 0.0, 0.0])
            q = float(f["quantity"])
            g[0], g[1], g[2], g[3] = g[0] + q, g[1] + q, g[2] + q * float(f["price"]), g[3] + float(f.get("fee") or 0.0)
        for o in sorted((o for o in self.pending if o.time < datetime.combine(day, OPEN_TIME)), key=lambda o: o.id):
            self._unwait(o)
            g = got.get(o.symbol.id.sid)
            if g is None or not g[1] or g[0] * o.quantity <= 0:
                o.status = OrderStatus.CANCELED
                self._event(o, f"the broker has no execution for it at the {day} open (not sent, or not filled); order canceled")
                continue
            wanted, q = o.quantity, math.copysign(min(abs(o.quantity), abs(g[0])), o.quantity)
            price, fee = g[2] / g[1], g[3] * abs(q / g[1])
            g[0] -= q
            self.cash -= q * price + fee
            self._trade_flow(self.portfolio[o.symbol].quantity, q, price, fee)
            self._mark.setdefault(o.symbol.id.sid, price)
            self.portfolio[o.symbol]._apply_fill(q, price, fee)
            self.traded += abs(q * price)
            o.quantity, o.status, o.price, o.fee, o.filled_on = q, OrderStatus.FILLED, price, fee, day
            self.fills.append(Fill(day, o.id, o.symbol.value, o.symbol.id.sid, q, price, fee, o.tag))
            self._event(o, f"the broker filled {q:g} of {wanted:g} shares" if q != wanted else "")
        # the broker's account is the truth
        theirs = {int(p["sid"]): p for p in real["positions"]}
        differ = []
        for sid in sorted(set(theirs) | set(held)):
            h = self.portfolio[self.ctx.symbol_of(sid)]
            q = float(theirs[sid]["quantity"]) if sid in theirs else 0.0
            if abs(h.quantity - q) > 1e-9:
                differ.append(f"{h.symbol.value} {h.quantity:g} -> {q:g}")
            h.quantity = q
            if sid in theirs and theirs[sid].get("avg_price"):
                h.average_price = float(theirs[sid]["avg_price"])
        cash = float(real["cash"])
        if abs(cash - self.cash) > 0.005:
            differ.append(f"cash {self.cash:,.2f} -> {cash:,.2f}")
        if differ:
            self.ctx.log("LOG", f"Account taken from the broker at the {day} open: " + ", ".join(differ))
        self.cash = cash
        self._last_close, self._borrow_per_year = None, 0.0      # its cash has the interest and the borrow fees in it already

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
