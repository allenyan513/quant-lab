"""GET /api/shadow, /api/shadow/{name}, /api/shadow/{name}/decisions/{date}: the
shadow ledgers (影子账本: qf/live/paper.py, ledger/<strategy>/) - booked here,
never sent to a broker - read only - `shadow run` and
`shadow mark` stay on the command line, where the ledger is checked and
committed. Each page says which command comes next.

The comparisons are qf.live.paper's: compare (NAV vs the strategy's own
backtest and the universe over the same sessions) and check (a decision vs
the backtest's on the same date, company by company). Both run the
simulator, so each is kept until the ledger or the store changes."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from fastapi import APIRouter, HTTPException, Request

from qf.api.backtests import engine_data
from qf.api.jsonify import columns, rows, value
from qf.api.strategies import found
from qf.calendar import Calendar
from qf.live import paper
from qf.live.ledger import Ledger
from qf.strategy.base import Schedule

router = APIRouter()


def _ledger(request: Request, name: str) -> Ledger:
    return Ledger(name, root=request.app.state.ledgers)


def _next_date(schedule: Schedule, after: pd.Timestamp) -> pd.Timestamp:
    """The schedule's next date after `after` on weekdays (holidays are not
    in the calendar yet, so the page says "about")."""
    day = after + pd.Timedelta(days=1)
    if schedule.kind == "month_end":
        return pd.offsets.BMonthEnd().rollforward(day)
    if schedule.kind == "week_end":
        return day + pd.offsets.Week(weekday=4) if day.weekday() != 4 else day
    return pd.offsets.BDay().rollforward(day)


def next_step(name: str, strategy, led: Ledger, cal: Calendar, now: pd.Timestamp | None = None) -> dict:
    """What to run next, from the ledger's state, how far the data goes and
    today's date: a decision is only written down beforehand while its fill
    session (the next close) has not passed, so a schedule date in the data
    that is older than that is not offered."""
    last = cal.last
    today = (now or pd.Timestamp.now()).normalize()
    update, run, mark = "python -m qf data update", f"python -m qf shadow run {name}", f"python -m qf shadow mark {name}"
    commit = f"检查 ledger/{name}/ 以后提交到 git（提交时间就是事先写下的证据）"
    schedule = strategy.schedule if strategy else Schedule.month_end()
    soon = f"{_next_date(schedule, max(last, today - pd.Timedelta(days=1))):%Y-%m-%d}"
    in_time = today <= last + pd.offsets.BDay(1)           # the decision's fill close is still ahead
    late = f"数据只到 {last:%Y-%m-%d}，那天的决定现在写已经晚了（成交日已经过去）"
    if not led.exists:
        if strategy and last in set(schedule.dates(cal, last, last)) and in_time:
            return {"what": f"可以开始第一期：数据到 {last:%Y-%m-%d}，正好是调仓日", "commands": [run], "then": commit}
        what = f"第一期在下一个调仓日（约 {soon}）收盘以后：先更新数据，再做决定"
        return {"what": what if in_time else f"{late}。{what}", "commands": [update, run], "then": commit}
    state = led.load()
    fill = led.registration().get("fill", "next_close")
    if state.pending:
        pending = pd.Timestamp(state.pending)
        filled = pending if fill == "same_close" else (cal.offset(pending, 1) if pending < last else None)
        if filled is not None and filled <= last:
            return {"what": f"{state.pending} 的订单在 {filled:%Y-%m-%d} 收盘成交：记账", "commands": [mark], "then": commit}
        return {"what": f"{state.pending} 的订单等下一个交易日收盘成交：数据更新到那天以后记账",
                "commands": [update, mark], "then": commit}
    done = led.decisions()
    due = [d for d in (schedule.dates(cal, done[-1], last) if done and strategy else [])
           if d > pd.Timestamp(done[-1])]
    if due and in_time:
        return {"what": f"数据到 {last:%Y-%m-%d}，{due[-1]:%Y-%m-%d} 是调仓日：做这一期的决定（会先记账到那天）",
                "commands": [run], "then": commit}
    if due:
        return {"what": f"{late}；错过的这一期补不回来。下一期在约 {soon}", "commands": [update, run], "then": commit}
    out = {"what": f"下一期在约 {soon} 收盘以后", "commands": [update, run], "then": commit}
    if state.last_marked and pd.Timestamp(state.last_marked) < last:
        out = {"what": f"账记到 {state.last_marked}，数据到 {last:%Y-%m-%d}：可以先记账；下一期在约 {soon}",
               "commands": [mark], "then": commit}
    return out


def _cached(request: Request, key: tuple, make):
    cache = getattr(request.app.state, "paper_cache", None)
    if cache is None:
        cache = request.app.state.paper_cache = {}
    if key not in cache:
        cache[key] = make()
    return cache[key]


def _key(request: Request, led: Ledger, *more) -> tuple:
    """Changes when the ledger is written (marks.csv, a new decision) or the store is."""
    stamp = max((f.stat().st_mtime for f in led.dir.rglob("*") if f.is_file()), default=0)
    return (str(led.dir), stamp, request.app.state.data.store.version(), *more)


@router.get("/shadow")
def list_paper(request: Request) -> dict:
    data = request.app.state.data
    cal = data.calendar
    # A daily strategy trades on the IBKR paper account (/api/ibkr-paper), not in a ledger here.
    strategies = {n: s for n, s in found().items() if s.schedule.kind != "daily"}
    root: Path = request.app.state.ledgers
    names = sorted(set(strategies) | ({p.name for p in root.iterdir() if (p / "state.json").exists()}
                                      if root.exists() else set()))
    out = []
    for name in names:
        s = strategies[name]() if name in strategies else None
        led = _ledger(request, name)
        row = {"name": name, "summary": (s.__doc__ or "").strip().split("\n")[0] if s else "",
               "ledger": led.exists, "next": next_step(name, s, led, cal)}
        if led.exists:
            reg, state = led.registration(), led.load()
            row.update({"registered": reg.get("registered"), "first_decision": reg.get("first_decision"),
                        "account": reg.get("account"), "nav": state.nav, "return": state.nav / reg["account"] - 1,
                        "last_marked": state.last_marked, "pending": state.pending, "decisions": len(led.decisions())})
        out.append(row)
    return {"last_session": f"{cal.last:%Y-%m-%d}", "root": str(root), "strategies": out}


@router.get("/shadow/{name}")
def get_paper(name: str, request: Request) -> dict:
    led = _ledger(request, name)
    if not led.exists:
        raise HTTPException(404, f"no paper ledger for {name!r} yet (ledger/{name}/)")
    strategies = found()
    s = strategies[name]() if name in strategies else None
    data = request.app.state.data
    reg, state = led.registration(), led.load()
    sec = data.table("securities").set_index("sid")
    pos = pd.DataFrame({"value": pd.Series(state.positions, dtype=float)})
    pos.index.name = "sid"
    pos["ticker"] = pd.Series(state.tickers).reindex(pos.index)
    pos["name"] = sec["name"].reindex(pos.index)
    pos["sector"] = sec["sector"].reindex(pos.index) if "sector" in sec else None
    pos["weight"] = pos["value"] / state.nav if state.nav else 0.0
    fills = led.table("fills.csv")
    days = led.decisions()
    decisions = []
    for i, d in enumerate(days):
        o = led.orders(d)
        f = fills[(fills["date"] >= pd.Timestamp(d)) & (fills["date"] < pd.Timestamp(days[i + 1]) if i + 1 < len(days)
                                                         else fills["date"] >= pd.Timestamp(d))] if len(fills) else fills
        decisions.append({"date": d, "orders": len(o), "buys": int((o["side"] == "BUY").sum()),
                          "sells": int((o["side"] == "SELL").sum()), "fills": len(f),
                          "filled": value(f["date"].min()) if len(f) else None})
    cmp = _cached(request, _key(request, led, "compare"),
                  lambda: paper.compare(s, engine_data(request.app), led)) if s else pd.DataFrame()
    marks = led.table("marks.csv")
    return {"name": name, "registration": reg,
            "state": {"cash": state.cash, "nav": state.nav, "last_marked": state.last_marked, "pending": state.pending},
            "positions": rows(pos.sort_values("value", ascending=False), "sid"),
            "decisions": list(reversed(decisions)),
            "marks": columns(marks.set_index("date"), "date") if len(marks) else {},
            "compare": columns(cmp, "date") if len(cmp) else None,
            "next": next_step(name, s, led, data.calendar)}


@router.get("/shadow/{name}/decisions/{day}")
def get_decision(name: str, day: str, request: Request) -> dict:
    led = _ledger(request, name)
    if not led.exists or day not in led.decisions():
        raise HTTPException(404, f"no decision of {name!r} on {day!r}")
    strategies = found()
    days = led.decisions()
    after = days[days.index(day) + 1] if day != days[-1] else None
    fills = led.table("fills.csv")
    if len(fills):
        fills = fills[(fills["date"] >= pd.Timestamp(day)) & ((fills["date"] < pd.Timestamp(after)) if after else True)]
    dec = led.decision(day)
    out = {"date": day, "decision": rows(dec), "orders": rows(led.orders(day)), "fills": rows(fills), "check": None}
    if name in strategies:
        c = _cached(request, _key(request, led, "check", day),
                    lambda: paper.check(strategies[name](), day, engine_data(request.app), led))
        out["check"] = {"rows": rows(c, "sid"), "same": value((c["status"] == "same").mean()) if len(c) else 1.0,
                        "companies": len(c)}
    return out
