"""The IBKR paper account (qf/live/daily.py) on the page IBKR 模拟盘:

    GET  /api/ibkr-paper                     every daily strategy and its sleeve
    GET  /api/ibkr-paper/{name}              the sleeve, marks, orders, fills (the book only, no Gateway)
    GET  /api/ibkr-paper/{name}/checks       connect to IB Gateway: account, positions, submit's checks
    POST /api/ibkr-paper/{name}/run          a job: sync, prices since the store (FMP, minutes), decide
    POST /api/ibkr-paper/{name}/submit       {ref}: the orders the page showed, if every check passes
    POST /api/ibkr-paper/{name}/sync         fills and order states

Submit is the one button that sends orders. It sends exactly the orders the
page showed (their ref), only to a paper account, only if every check
passes - the same function as `python -m qf ibkr-paper submit`.
"""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from qf.api.jsonify import record, rows, value
from qf.api.strategies import found
from qf.live import daily, ibkr

router = APIRouter()


def _strategies() -> dict:
    return {n: s for n, s in found().items() if s.schedule.kind == "daily"}


def _strategy(name: str):
    s = _strategies()
    if name not in s:
        raise HTTPException(404, f"no daily strategy named {name!r} in strategies/")
    return s[name]()


def _book(request: Request, name: str) -> daily.Book:
    return daily.Book(name, root=request.app.state.ib_books)


def _connect(request: Request):
    return request.app.state.ib_connect()


def commands(name: str) -> dict:
    return {"run": f"python -m qf ibkr-paper run {name}", "submit": f"python -m qf ibkr-paper submit {name}",
            "sync": f"python -m qf ibkr-paper sync {name}"}


@router.get("/ibkr-paper")
def list_books(request: Request) -> dict:
    out = []
    for name, cls in sorted(_strategies().items()):
        out.append({"name": name, "summary": (cls.__doc__ or "").strip().split("\n")[0],
                    **record(daily.status(_book(request, name)))})
    return {"root": str(request.app.state.ib_books), "strategies": out}


@router.get("/ibkr-paper/{name}")
def get_book(name: str, request: Request) -> dict:
    s = _strategy(name)
    book = _book(request, name)
    out = {"name": name, "summary": (type(s).__doc__ or "").strip(), "params": s.params, "fill": s.fill,
           "commands": commands(name), "registered": book.exists, "limits": {
               "capital": daily.CAPITAL, "order_type": daily.ORDER_TYPE, "min_trade": daily.MIN_TRADE,
               "max_order": daily.MAX_ORDER, "max_orders": daily.MAX_ORDERS, "max_sleeve": daily.MAX_SLEEVE,
               "cutoff_minutes": daily.CUTOFF.total_seconds() / 60, "data_ready": f"{daily.DATA_READY:%H:%M}"}}
    if not book.exists:
        return out
    meta, state = book.meta(), book.load()
    marks = book.table("marks.csv")
    days = book.order_days()
    latest = book.orders(days[-1]) if days else None
    price = book.decision(latest["decided"]).set_index("ticker")["price"] if latest else pd.Series(dtype=float)
    positions = [{"ticker": t, "shares": n, "price": value(price.get(t)),
                  "value": value(n * price.get(t, float("nan")))} for t, n in sorted(state["shares"].items())]
    fills = book.table("fills.csv")
    out.update({
        "book": record({k: v for k, v in meta.items() if k not in ("params",)}),
        "state": {"cash": state["cash"], "last_marked": state["last_marked"]},
        "positions": positions,
        "marks": rows(marks),
        "orders": [{k: o.get(k) for k in ("decided", "fill_session", "status", "ref", "submitted", "by")}
                   | {"count": len(o["orders"])} for o in (book.orders(d) for d in reversed(days))],
        "latest": latest,
        "decision": rows(book.decision(latest["decided"])) if latest else [],
        "fills": rows(fills.iloc[::-1].head(100)) if len(fills) else [],
    })
    return out


@router.get("/ibkr-paper/{name}/checks")
def get_checks(name: str, request: Request) -> dict:
    _strategy(name)
    book = _book(request, name)
    try:
        with _connect(request) as ib:
            out = {"connected": True, "account": ib.summary(), "positions": ib.positions(), "checks": None}
            latest = book.latest_orders() if book.exists else None
            if latest and latest["status"] == "proposed":
                out["checks"] = daily.checks(book, ib, latest)
                out["ref"] = latest["ref"]
            return out
    except (ConnectionError, ibkr.NotPaper) as e:
        return {"connected": False, "error": str(e)}


@router.post("/ibkr-paper/{name}/run")
def start_run(name: str, request: Request) -> dict:
    s = _strategy(name)
    app = request.app
    book = _book(request, name)
    job = app.state.jobs.submit("ibkr", {"strategy": name}, commands(name)["run"],
                                lambda: daily.run(s, app.state.ib_connect, data=app.state.data, book=book))
    return app.state.jobs.view(job)


class SubmitIn(BaseModel):
    ref: str


@router.post("/ibkr-paper/{name}/submit")
def post_submit(name: str, body: SubmitIn, request: Request) -> dict:
    _strategy(name)
    book = _book(request, name)
    try:
        with _connect(request) as ib:
            o = daily.submit(book, ib, by="web", ref=body.ref)
    except (ConnectionError, ibkr.NotPaper, RuntimeError) as e:
        raise HTTPException(409, str(e)) from e
    return o


@router.post("/ibkr-paper/{name}/sync")
def post_sync(name: str, request: Request) -> dict:
    _strategy(name)
    book = _book(request, name)
    if not book.exists:
        raise HTTPException(404, f"{name} 还没有账本：先 run")
    try:
        with _connect(request) as ib:
            return record(daily.sync(book, ib))
    except (ConnectionError, ibkr.NotPaper) as e:
        raise HTTPException(409, str(e)) from e
