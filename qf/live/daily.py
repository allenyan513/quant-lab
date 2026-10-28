"""IBKR 模拟盘: a strategy on the IBKR paper account, trading every
session, with a person (or, later, a schedule) approving each day's orders.

    python -m qf ibkr-paper run reversal_daily        # after 18:00 ET: sync fills, prices, mark, decide
    python -m qf ibkr-paper submit reversal_daily     # the next session, before 15:45 ET: checks, then MOC orders
    python -m qf ibkr-paper sync reversal_daily       # fills and order states from the Gateway (run does it too)
    python -m qf ibkr-paper status reversal_daily

run     1. sync: the strategy's fills since the last sync (orderRef
           "<name>:<date>") move its cash and shares; its order states.
        2. prices: the qf store is monthly (data/qf/ ends at the last
           update), so the sessions since come from FMP for the strategy's
           universe only, spliced on with the update's own rules
           (qf/data/update.py fetch_prices / merge_prices) into a Data that
           lives in memory - the store is never written.
        3. mark the sleeve at the newest close, 4. ask the strategy for
           target weights through a Context of that close (the backtest's
           code path, risk rules included), its execution rules on the
           sleeve's holdings, whole shares, orders; a change under
           MIN_TRADE dollars is skipped too. They wait as "proposed" for
           the next session.
submit  on that session, before CUTOFF: the checks below, all of them must
        pass, then one order per company (sells first), market-on-close.
        No retries and no "skip the checks" switch.

The account is shared (other positions may be in it), so the strategy
keeps its own sleeve: CAPITAL dollars, its own cash and shares, changed
only by fills that carry its orderRef. A position the account has less of
than the sleeve says (a split, a hand trade) stops the next submit.

    data/ib/<name>/        (gitignored, like the store)
      book.json             what was registered: strategy, capital, account, order type
      state.json            cash, shares by ticker, sids and IBKR contract ids, last mark
      decisions/<date>.csv  each decision: target weight, close, held, target and order shares
      orders/<date>.json    its orders and their life: proposed -> submitted -> done (or expired)
      fills.csv             every fill from IBKR: time, ticker, shares, price, commission
      marks.csv             the sleeve every session it was marked: NAV, cash, holdings

Known gaps (MVP): dividends go to the account, not the sleeve's cash; a
split is caught by the position check, not adjusted for; the Gateway only
hands back about a day of executions, so a run skipped for days needs the
fills put in by hand.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from qf import paths
from qf.backtest import code_version
from qf.data import spikes
from qf.data import update as U
from qf.data.context import Context, Data
from qf.live.ibkr import ET, Broker, ib_symbol
from qf.strategy.base import Strategy

ROOT = paths.DATA / "ib"     # not in git: it changes every day, and IBKR keeps its own record of every order
CAPITAL = 100_000.0               # the sleeve; the paper account itself is bigger and holds other things
ORDER_TYPE = "MOC"                # fill="next_close": the close the backtest fills at
DATA_READY = U.DATA_READY        # ET: FMP's end-of-day prices for that day are final by then
SPIKE_SESSIONS = 10               # an unreviewed price spike this recent stops an order in that company
CUTOFF = pd.Timedelta(minutes=15)  # before the session's close: NYSE takes MOC orders until 15:50
MIN_SESSION_SHARE = 0.9           # a new session needs prices for 90% of the universe
MIN_TRADE = 500.0                 # dollars: smaller rebalances are skipped (a sale to zero never is), on top of the
                                  # strategy's execution.min_trade - IBKR's $1 minimum commission is 0.2% of $500
MAX_ORDER = 0.25                  # one order at most a quarter of the sleeve
MAX_ORDERS = 40
MAX_SLEEVE = 0.5                  # the sleeve at most half the account
DONE = {"Filled", "Cancelled", "ApiCancelled", "Inactive", "Ended"}   # Ended: gone from the open orders unfilled


def now_et() -> datetime:
    return datetime.now(ET)


# ---------------------------------------------------------------------------
# the book
# ---------------------------------------------------------------------------
class Book:
    def __init__(self, name: str, root: Path | None = None) -> None:
        self.name = name
        self.dir = (root if root is not None else ROOT) / name

    @property
    def exists(self) -> bool:
        return (self.dir / "book.json").exists()

    def register(self, strategy: Strategy, capital: float, account: str, order_type: str = ORDER_TYPE) -> dict:
        if self.exists:
            raise FileExistsError(f"{self.dir} is already registered")
        only_moc(strategy)
        (self.dir / "decisions").mkdir(parents=True)
        (self.dir / "orders").mkdir()
        meta = {**strategy.describe(), "capital": capital, "account": account, "order_type": order_type,
                "registered": f"{now_et():%Y-%m-%d %H:%M} ET", "code_version": code_version()}
        (self.dir / "book.json").write_text(json.dumps(meta, indent=2, default=str))
        self.save({"cash": capital, "shares": {}, "sids": {}, "con_ids": {}, "last_marked": None})
        return meta

    def meta(self) -> dict:
        return json.loads((self.dir / "book.json").read_text())

    def load(self) -> dict:
        return json.loads((self.dir / "state.json").read_text())

    def save(self, state: dict) -> None:
        (self.dir / "state.json").write_text(json.dumps(state, indent=2, sort_keys=True))

    def write_decision(self, day: str, decision: pd.DataFrame) -> None:
        decision.to_csv(self.dir / "decisions" / f"{day}.csv", index=False)

    def decision(self, day: str) -> pd.DataFrame:
        return pd.read_csv(self.dir / "decisions" / f"{day}.csv", dtype={"sid": str})

    def order_days(self) -> list[str]:
        return sorted(f.stem for f in (self.dir / "orders").glob("*.json"))

    def orders(self, day: str) -> dict:
        return json.loads((self.dir / "orders" / f"{day}.json").read_text())

    def save_orders(self, day: str, orders: dict) -> None:
        (self.dir / "orders" / f"{day}.json").write_text(json.dumps(orders, indent=2, default=str))

    def latest_orders(self) -> dict | None:
        days = self.order_days()
        return self.orders(days[-1]) if days else None

    def append(self, name: str, rows: pd.DataFrame) -> None:
        f = self.dir / name
        rows.to_csv(f, mode="a", header=not f.exists(), index=False)

    def table(self, name: str) -> pd.DataFrame:
        f = self.dir / name
        return pd.read_csv(f, dtype={"sid": str, "exec_id": str}) if f.exists() else pd.DataFrame()


# ---------------------------------------------------------------------------
# 1. sync
# ---------------------------------------------------------------------------
def sync(book: Book, broker: Broker) -> dict:
    """New fills into the sleeve; each submitted order's state from IBKR."""
    state = book.load()
    by_con = {int(v): k for k, v in state["con_ids"].items()}
    seen = set(book.table("fills.csv").get("exec_id", pd.Series(dtype=str)).astype(str))
    new = []
    for f in broker.fills(f"{book.name}:"):
        if str(f["exec_id"]) in seen:
            continue
        ticker = by_con.get(int(f["con_id"]), f["symbol"].replace(" ", "-"))
        held = state["shares"].get(ticker, 0) + f["shares"]
        state["shares"][ticker] = held
        if abs(held) < 1e-9:
            state["shares"].pop(ticker)
        state["cash"] -= f["shares"] * f["price"] + f["commission"]
        new.append({**f, "ticker": ticker})
    if new:
        book.append("fills.csv", pd.DataFrame(new)[["exec_id", "time", "ref", "ticker", "symbol", "con_id", "shares",
                                                      "price", "commission"]])
    state["shares"] = {k: int(round(v)) for k, v in state["shares"].items()}
    book.save(state)

    # An order still open has IBKR's state; one that is not was filled (its
    # fills add up to it) or ended without filling (cancelled, rejected).
    live = {(o["ref"], int(o["con_id"])): o for o in broker.orders(f"{book.name}:")}
    fills = book.table("fills.csv")
    filled = fills.groupby(["ref", "con_id"])["shares"].sum().abs().to_dict() if len(fills) else {}
    for day in book.order_days():
        o = book.orders(day)
        if o["status"] not in ("submitted", "partial"):
            continue
        for x in o["orders"]:
            if x.get("order_id") is None:
                continue
            key = (o["ref"], int(x["con_id"]))
            got = filled.get(key, 0.0)
            if key in live:
                x.update(status=live[key]["status"], filled=max(got, live[key]["filled"]))
            else:
                x.update(status="Filled" if got >= x["shares"] else "Ended", filled=got)
        if all(x.get("status") in DONE for x in o["orders"] if x.get("order_id") is not None):
            o["status"] = "done"
        book.save_orders(day, o)
    return {"new_fills": len(new), "cash": state["cash"], "shares": state["shares"]}


# ---------------------------------------------------------------------------
# 2. prices since the store's last session
# ---------------------------------------------------------------------------
def data_through(now: datetime) -> pd.Timestamp:
    """The newest calendar day whose end-of-day prices are final (qf.data.update.final_day)."""
    return U.final_day(now)


def tickers(data: Data, sids) -> pd.Series:
    lst = data.table("listings").sort_values("month").drop_duplicates("sid", keep="last").set_index("sid")["ticker"]
    return lst.reindex(pd.Index(sids))


def live_data(data: Data, sids, through: pd.Timestamp, client) -> Data:
    """`data` with the sessions after its last one, for `sids` only, from FMP."""
    cal = data.calendar
    start = cal.last
    if through <= start:
        return data
    t = tickers(data, sids).dropna()
    todo = pd.DataFrame({"sid": t.index, "ticker": t.to_numpy(), "is_new": False})
    new = U.fetch_prices(client, todo, start, through)
    if new.empty:
        return data
    counts = new[new["date"] > start].groupby("date")["sid"].nunique()
    sessions = counts.index[counts >= MIN_SESSION_SHARE * len(todo)]
    if not len(sessions):
        return data
    days = cal.sessions().append(pd.DatetimeIndex(sessions))
    new = new[new["date"].isin(days)]
    p = data.table("prices_daily")
    old = p[p["sid"].isin(set(todo["sid"]))].copy()
    prices, _ = U.merge_prices(old, new, start)
    return data.replace(prices_daily=prices, calendar=pd.DataFrame({"date": days}))


# ---------------------------------------------------------------------------
# 3-4. mark and decide
# ---------------------------------------------------------------------------
def closes(data: Data, day: pd.Timestamp) -> pd.Series:
    """Each company's close at `day` (its last one, if it did not trade that day)."""
    c = data.matrix("adj_close")
    return c.loc[:day].ffill().iloc[-1]


def mark(book: Book, data: Data, day: pd.Timestamp) -> dict:
    state = book.load()
    close = closes(data, day)
    value = sum(n * float(close.get(state["sids"].get(t), np.nan)) for t, n in state["shares"].items())
    if not np.isfinite(value):
        missing = [t for t in state["shares"] if not np.isfinite(close.get(state["sids"].get(t), np.nan))]
        raise RuntimeError(f"no close on {day:%Y-%m-%d} for {missing}")
    row = {"date": f"{day:%Y-%m-%d}", "nav": state["cash"] + value, "cash": state["cash"], "holdings": value,
           "positions": len(state["shares"])}
    marks = book.table("marks.csv")
    if len(marks) and row["date"] in set(marks["date"]):
        marks = marks[marks["date"] != row["date"]]
        (book.dir / "marks.csv").unlink()
        if len(marks):
            book.append("marks.csv", marks)
    book.append("marks.csv", pd.DataFrame([row]))
    state["last_marked"] = row["date"]
    book.save(state)
    return row


def next_session(sessions: list[dict], day: pd.Timestamp) -> dict:
    nxt = [s for s in sessions if s["date"] > day and s["open"] is not None]
    if not nxt:
        raise RuntimeError(f"IBKR lists no trading session after {day:%Y-%m-%d}")
    return nxt[0]


def only_moc(strategy: Strategy) -> None:
    """Orders here are market-on-close for the next session: the backtest's
    fill="next_close". Another fill would trade at a price the backtest
    never assumed."""
    if strategy.fill != "next_close":
        raise ValueError(f"{strategy.name}: IBKR 模拟盘只下 MOC 单（fill='next_close'），这个策略是 fill={strategy.fill!r}")


def decide(book: Book, strategy: Strategy, data: Data, day: pd.Timestamp, sessions: list[dict]) -> dict:
    """The orders of the decision at `day`'s close, saved as proposed."""
    only_moc(strategy)
    for d in book.order_days():
        o = book.orders(d)
        if o["status"] in ("submitted", "partial"):
            raise RuntimeError(f"{d} 的订单还没全部结束（{o['status']}）：先 sync，或者在 IBKR 里看看")
        if o["status"] == "proposed":
            o["status"] = "expired"                    # never sent; a newer decision replaces it
            book.save_orders(d, o)
    nav = mark(book, data, day)["nav"]
    state = book.load()
    close = closes(data, day)
    held = pd.Series({state["sids"][t]: n for t, n in state["shares"].items()}, dtype=float)
    weights = held * close.reindex(held.index) / nav
    ctx = Context(data, day, portfolio=weights)
    target = strategy.decide(ctx)
    target = pd.Series(dtype=float) if target is None else target[target != 0]
    sids = target.index.union(held.index)
    price = close.reindex(sids)
    trade_to = strategy.execution.trades(weights, target)             # step 5, the backtest's rule
    want = np.floor(trade_to.reindex(sids).fillna(0) * nav / price).fillna(0).astype(int)
    have = held.reindex(sids).fillna(0).astype(int)
    order = want - have
    order[order.index.isin(strategy.execution.small(weights, target))] = 0
    small = (order != 0) & (want != 0) & ((order * price).abs() < MIN_TRADE)     # and the broker's floor
    order[small] = 0
    known = {v: k for k, v in state["sids"].items()}
    tick = tickers(data, sids).fillna(pd.Series({s: known.get(s) for s in sids}))
    decision = pd.DataFrame({"sid": sids, "ticker": tick.to_numpy(), "target_weight": target.reindex(sids).fillna(0).to_numpy(),
                             "price": price.to_numpy(), "held": have.to_numpy(), "target_shares": want.to_numpy(),
                             "order_shares": order.to_numpy()})
    key = f"{day:%Y-%m-%d}"
    book.write_decision(key, decision)
    traded = pd.Index(decision.loc[decision["order_shares"] != 0, "sid"])
    p = data.table("prices_daily")
    recent = data.calendar.sessions(end=day)[-SPIKE_SESSIONS:]
    spiky = spikes.suspects(p[p["sid"].isin(traded) & p["date"].isin(recent)], since=recent[0]) if len(traded) else []
    nxt = next_session(sessions, day)
    o = decision[decision["order_shares"] != 0]
    orders = {"decided": key, "fill_session": f"{nxt['date']:%Y-%m-%d}", "close": nxt["close"].isoformat(),
              "ref": f"{book.name}:{key}", "order_type": book.meta()["order_type"], "status": "proposed",
              "created": now_et().isoformat(timespec="seconds"), "nav": nav,
              "spikes": [{"sid": r.sid, "ticker": r.ticker, "date": f"{r.date:%Y-%m-%d}", "ret": round(float(r.ret), 4)}
                         for r in (spiky.itertuples() if len(spiky) else [])],
              "orders": [{"sid": r.sid, "ticker": r.ticker, "side": "BUY" if r.order_shares > 0 else "SELL",
                          "shares": abs(int(r.order_shares)), "ref_price": round(float(r.price), 2)}
                         for r in o.sort_values("order_shares").itertuples()]}      # sells first
    for r in decision.itertuples():
        state["sids"].setdefault(r.ticker, r.sid)
    book.save(state)
    book.save_orders(key, orders)
    return orders


def run(strategy: Strategy, connect, data: Data | None = None, client=None, book: Book | None = None,
        capital: float = CAPITAL, now: datetime | None = None) -> dict:
    """Sync, bring prices forward, mark and decide at the newest close.
    `connect()`: a broker for a with-block (qf.live.ibkr.connect); the
    Gateway is held only while it is asked, not through the FMP minutes."""
    from qf.data.fmp import Client
    data = data or Data(engine=True)
    book = book or Book(strategy.name)
    now = now or now_et()
    with connect() as broker:
        if not book.exists:
            book.register(strategy, capital, broker.account)
        synced = sync(book, broker)
    state = book.load()
    base = Context(data, data.calendar.last)
    sids = strategy.universe(base).union(pd.Index(list(state["sids"].values())))
    live = live_data(data, sids, data_through(now), client or Client())
    day = live.calendar.last
    done = book.order_days()
    if done and done[-1] >= f"{day:%Y-%m-%d}":
        return {"synced": synced, "decided": None, "day": f"{day:%Y-%m-%d}",
                "note": f"{done[-1]} 已经做过决定；新的收盘价要等 {DATA_READY:%H:%M} ET 以后"}
    with connect() as broker:
        hours = broker.sessions()
    orders = decide(book, strategy, live, day, hours)
    return {"synced": synced, "decided": orders["decided"], "fill_session": orders["fill_session"],
            "orders": len(orders["orders"]), "nav": orders["nav"]}


# ---------------------------------------------------------------------------
# submit
# ---------------------------------------------------------------------------
def checks(book: Book, broker: Broker, orders: dict, now: datetime | None = None) -> list[dict]:
    """Every check submit needs to pass, each {check, ok, detail}. Looks up
    (and remembers) the IBKR contract of each order."""
    now = now or now_et()
    out = []

    def add(check: str, ok: bool, detail: str) -> None:
        out.append({"check": check, "ok": bool(ok), "detail": detail})

    meta, state = book.meta(), book.load()
    add("模拟盘账户", broker.account.startswith("DU") and broker.account == meta["account"],
        f"连上的是 {broker.account}，账本登记的是 {meta['account']}")
    cutoff = pd.Timestamp(orders["close"]) - CUTOFF
    today, fill = f"{now:%Y-%m-%d}", orders["fill_session"]
    clock = f"现在是 {today} {now:%H:%M} ET"
    if today < fill:
        detail = f"还没到成交日：只能在 {fill} 当天、{cutoff:%H:%M} ET 之前发出；{clock}"
    elif today == fill and now < cutoff:
        detail = f"今天就是成交日，{cutoff:%H:%M} ET 截止；{clock}"
    else:
        detail = f"已经过了截止时间 {fill} {cutoff:%H:%M} ET，这批订单不能再发；下一次运行会换成新的一批。{clock}"
    add("成交日", today == fill and now < cutoff, detail)
    sent, done = broker.orders(orders["ref"]), broker.fills(orders["ref"])
    add("还没发过", orders["status"] == "proposed" and not sent and not done,
        f"状态 {orders['status']}；IBKR 里带 {orders['ref']} 的挂单 {len(sent)} 笔、成交 {len(done)} 笔")
    bad = []
    for x in orders["orders"]:
        try:
            con = state["con_ids"].get(x["ticker"]) or broker.contract(x["ticker"])["con_id"]
            x["con_id"] = state["con_ids"][x["ticker"]] = int(con)
        except LookupError as e:
            bad.append(str(e))
    book.save(state)
    add("合约", not bad, "; ".join(bad) or f"{len(orders['orders'])} 个合约都在 IBKR 找到了")
    rev = spikes.reviews()
    seen = set(zip(rev["sid"], rev["date"].dt.strftime("%Y-%m-%d")))
    open_ = [x for x in orders.get("spikes", []) if (x["sid"], x["date"]) not in seen]
    add("价格异常", not open_, "下单的公司最近 10 个交易日没有未复核的价格跳变" + (
        "；要先在 qf/data/price_reviews.csv 判定: " + ", ".join(f"{x['ticker']} {x['date']} {x['ret']:+.0%}" for x in open_)
        if open_ else ""))
    nav = orders["nav"]
    value = [x["shares"] * x["ref_price"] for x in orders["orders"]]
    big = [x["ticker"] for x, v in zip(orders["orders"], value) if v > MAX_ORDER * nav]
    add("单笔金额", not big, f"单笔上限 {MAX_ORDER:.0%} × ${nav:,.0f}" + (f"；超了: {big}" if big else ""))
    add("订单数", len(orders["orders"]) <= MAX_ORDERS, f"{len(orders['orders'])} 笔（上限 {MAX_ORDERS}）")
    buys = sum(v for x, v in zip(orders["orders"], value) if x["side"] == "BUY")
    sells = sum(v for x, v in zip(orders["orders"], value) if x["side"] == "SELL")
    add("现金", buys <= state["cash"] + sells + 0.05 * nav,
        f"买 ${buys:,.0f}，卖 ${sells:,.0f}，账本现金 ${state['cash']:,.0f}")
    pos = broker.positions()
    over = [x["ticker"] for x in orders["orders"] if x["side"] == "SELL"
            and x["shares"] > min(state["shares"].get(x["ticker"], 0), pos.get(ib_symbol(x["ticker"]), 0))]
    add("卖出不超过持仓", not over, "只卖账本里有、账户里也有的股数" + (f"；超了: {over}" if over else ""))
    short = [t for t, n in state["shares"].items() if pos.get(ib_symbol(t), 0) < n]
    add("账本对账", not short, "账户里的股数不少于账本" + (f"；账户里少了: {short}" if short else ""))
    acct = broker.summary()
    add("资金", acct.get("available_funds", 0) >= buys - sells and nav <= MAX_SLEEVE * acct.get("net_liquidation", 0),
        f"账户净值 ${acct.get('net_liquidation', 0):,.0f}，可用 ${acct.get('available_funds', 0):,.0f}；"
        f"策略占用 ${nav:,.0f}（上限 {MAX_SLEEVE:.0%}）")
    return out


def submit(book: Book, broker: Broker, by: str, now: datetime | None = None, ref: str | None = None) -> dict:
    """Send the newest proposed orders, if every check passes. `ref`: the
    orders the person looked at (a page left open over a new decision
    must not send the new one)."""
    orders = book.latest_orders()
    if orders is None:
        raise RuntimeError("还没有订单：先 qf ibkr-paper run")
    if ref is not None and ref != orders["ref"]:
        raise RuntimeError(f"你看的是 {ref}，最新的订单是 {orders['ref']}：刷新页面再确认")
    result = checks(book, broker, orders, now)
    failed = [c for c in result if not c["ok"]]
    if failed:
        raise RuntimeError("检查没过，没有下单：" + "；".join(f"{c['check']}（{c['detail']}）" for c in failed))
    orders.update(status="partial", submitted=(now or now_et()).isoformat(timespec="seconds"), by=by)
    day = orders["decided"]
    try:
        for x in orders["orders"]:
            got = broker.place(x, orders["ref"], orders["order_type"])
            x.update(order_id=got["order_id"], status=got["status"], errors=got["errors"])
            book.save_orders(day, orders)
    except Exception:
        book.save_orders(day, orders)                  # what was placed stays on record; nothing is retried
        raise
    orders["status"] = "submitted"
    book.save_orders(day, orders)
    return orders


def status(book: Book) -> dict:
    if not book.exists:
        return {"registered": False}
    meta, state = book.meta(), book.load()
    marks = book.table("marks.csv")
    last = marks.iloc[-1].to_dict() if len(marks) else {}
    o = book.latest_orders()
    return {"registered": True, "capital": meta["capital"], "account": meta["account"], "cash": state["cash"],
            "shares": state["shares"], "last_marked": state["last_marked"], "nav": last.get("nav"),
            "return": last["nav"] / meta["capital"] - 1 if last else None,
            "latest_orders": None if o is None else {k: o[k] for k in ("decided", "fill_session", "status", "ref")}
            | {"orders": len(o["orders"])}}
