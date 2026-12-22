"""A node's HTTP API (Allen 2026-12-21): what the node is doing, for anything outside it (a script, a dashboard, you with
curl). Read-only: it answers from the files the node writes (paper.py, trade.py) and from node.json, and changes nothing. To
stop a node: `ql live stop`.

    GET /health            is the node alive: its state and last heartbeat
    GET /status            the node (state, interval, last tick and its result) and what it trades (account, last day, next
                           open, the running segment, code and data versions)
    GET /account           the account after its last day: cash, equity, positions, statistics; on IBKR also what IBKR said
    GET /orders[?day=D]    the orders waiting for the open after D (default: the last day); on IBKR also the record of the send
    GET /fills             the fills, newest first (?limit=50&offset=0&symbol=SPY)
    GET /days              one row per trading day (cash, equity, the benchmark, fills, fees), totals and statistics
    GET /logs[?n=50]       the last lines of the node's log
    GET /docs              this list, with every field, as a page (FastAPI's)

and, for people, the pages page.py draws from the same files (Allen 2026-12-22):

    GET /                  this node: its state, the account, the next open's orders, fills, days, the log
    GET /nodes             every node on this laptop (a node's container has all of <data>/live/)
    GET /nodes/<name>/<broker>   another node's page, read from its files (how a stopped node is shown)

One node, one API: the node serves it from a thread of its own process, reachable on the laptop's 127.0.0.1 only and with no password (it is read-only,
and reaches no further than this machine). The port is the node's own (node.json "port", from 8701 up: node.free_port); `ql live
list` shows it. A request never waits for a tick: the files are whole at every moment (each is written once, or replaced whole).
"""
from __future__ import annotations

import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from quantlab.data import calendar as cal

from . import node, page, paper, trade, view

HOST = "127.0.0.1"
ASSETS = Path(__file__).parent / "assets"      # the pages' stylesheet and fonts
STARTED_WITHIN = 5.0        # seconds serve() waits to know whether the port could be taken


def create_app(settings, name: str, broker: str = paper.SIM) -> FastAPI:
    """The API of one node: strategy `name` on `broker`, read from settings.data_root."""
    root = settings.data_root
    app = FastAPI(title=f"QuantLab node: {name} on {broker}", version="1",
                  description="Read-only: what this node is doing. It answers from the files the node writes.")

    def account() -> tuple[dict, dict]:
        """(the running account, its days index), or 404 while the node has not opened one."""
        acct = paper.running(paper.read_accounts(root, name, broker))
        index = paper.read_days(root, name, acct["id"], broker) if acct else None
        if not index or not index.get("latest"):
            raise HTTPException(404, f"{name} has no account on {broker} yet: the node's first tick opens it (GET /status says where it is)")
        return acct, index

    def day_file(acct: dict, day: date) -> dict:
        try:
            return paper.read_day(root, name, acct["id"], day, broker)
        except FileNotFoundError:
            raise HTTPException(404, f"{name} has no stored day {day} (GET /days lists them)") from None

    @app.get("/health")
    def health() -> dict:
        state = node.read_state(settings, name, broker)
        beat = state.get("heartbeat")
        return {"name": name, "broker": broker, "status": node.status(settings, name, broker=broker),
                "heartbeat": datetime.fromtimestamp(float(beat), UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if beat else None,
                "last_tick": state.get("last_tick")}

    @app.get("/status")
    def status() -> dict:
        state = node.read_state(settings, name, broker)
        out = {"name": name, "broker": broker, "status": node.status(settings, name, broker=broker),
               **{k: state.get(k) for k in ("pid", "port", "every", "started_at", "stopped_at", "ticking", "last_tick",
                                            "last_result", "failed", "waiting")},
               "account": None}
        acct = paper.running(paper.read_accounts(root, name, broker))
        index = paper.read_days(root, name, acct["id"], broker) if acct else None
        if acct:
            out["account"] = {"id": acct["id"], "since": acct.get("start"), "starting_cash": acct.get("cash"),
                              "broker_account": acct.get("broker"), "latest": (index or {}).get("latest"),
                              "next_open": (index or {}).get("next_open"),
                              "segment": acct["segments"][-1] if acct.get("segments") else None}
        if index and index.get("latest"):
            last = day_file(acct, date.fromisoformat(index["latest"]))
            out.update({k: last.get(k) for k in ("code", "engine", "commit", "data_version", "generated_at")})
        return out

    @app.get("/account")
    def get_account() -> dict:
        acct, index = account()
        last = day_file(acct, date.fromisoformat(index["latest"]))
        return {"account": acct["id"], "day": last["day"], "next_open": index.get("next_open"),
                **{k: last.get(k) for k in ("cash", "holdings", "equity", "benchmark", "dividends", "positions")},
                "starting_cash": acct.get("cash"), "since": acct.get("start"),
                "totals": index.get("totals") or {}, "statistics": index.get("statistics") or {},
                "broker": last.get("broker"), "warnings": last.get("warnings") or []}

    @app.get("/orders")
    def orders(day: Annotated[date | None, Query(description="a stored trading day; default: the account's last day")] = None) -> dict:
        acct, index = account()
        day = day or date.fromisoformat(index["latest"])
        doc = day_file(acct, day)
        open_day = cal.next_session(day)
        sent = None
        if broker == trade.IBKR:
            record = trade.sent_path(root, name, open_day)
            sent = trade.read_sent(record) if record.is_file() else None
        return {"account": acct["id"], "day": doc["day"], "open": open_day.isoformat(), "orders": doc.get("open_orders") or [],
                "placed_that_day": doc.get("orders_next") or [], "sent": sent}

    @app.get("/fills")
    def fills(limit: Annotated[int, Query(ge=1, le=1000)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
              symbol: Annotated[str | None, Query(description="only this stock")] = None) -> dict:
        acct, index = account()
        return paper.fills(root, name, acct["id"], index["days"], limit=limit, offset=offset, symbol=symbol, broker=broker)

    @app.get("/days")
    def days() -> dict:
        acct, index = account()
        return {"account": acct["id"], "latest": index["latest"], "next_open": index.get("next_open"), "days": index["days"],
                "totals": index.get("totals") or {}, "statistics": index.get("statistics") or {}}

    @app.get("/logs")
    def logs(n: Annotated[int, Query(ge=1, le=5000, description="how many lines, from the end")] = 50) -> dict:
        f = node.folder(settings, name, broker) / "node.log"
        lines = f.read_text(encoding="utf-8").splitlines()[-n:] if f.is_file() else []
        return {"name": name, "broker": broker, "lines": lines}

    # -- The pages: the same files, drawn for people (page.py). Not in /docs: they are not part of the API. --

    def node_page(request: Request, which: tuple[str, str]) -> HTMLResponse:
        html = page.node(view.one(settings, *which), view.all_nodes(settings), here=(name, broker),
                         host=request.url.hostname or HOST, cloud=settings.cloud)
        return HTMLResponse(html)

    @app.get("/", include_in_schema=False)
    def this_node(request: Request) -> HTMLResponse:
        return node_page(request, (name, broker))

    @app.get("/nodes", include_in_schema=False)
    def all_nodes(request: Request) -> HTMLResponse:
        return HTMLResponse(page.nodes(view.all_nodes(settings), here=(name, broker), host=request.url.hostname or HOST))

    @app.get("/nodes/{other}/{other_broker}", include_in_schema=False)
    def other_node(request: Request, other: str, other_broker: str) -> HTMLResponse:
        if (other, other_broker) not in node.nodes(settings):
            raise HTTPException(404, f"no node {other} on {other_broker} on this laptop (GET /nodes lists them)")
        return node_page(request, (other, other_broker))

    app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")
    return app


class Served:
    """The API running in a thread of the node. stop() ends it."""

    def __init__(self, server: uvicorn.Server, thread: threading.Thread, port: int):
        self.server, self.thread, self.port = server, thread, port

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}"

    def stop(self, wait: float = 5.0) -> None:
        self.server.should_exit = True
        self.thread.join(wait)


def serve(settings, name: str, broker: str, port: int, sleep=time.sleep, host: str = HOST) -> Served | None:
    """Start the node's API on `host`:`port`, in a thread that ends with the process. None when the port could not be
    taken (another program has it): the node trades on without an API, and says so. host: 127.0.0.1, or 0.0.0.0 inside a
    container, whose port Docker publishes on the laptop's 127.0.0.1 only (docker.py)."""
    config = uvicorn.Config(create_app(settings, name, broker), host=host, port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)

    def run() -> None:
        try:
            server.run()
        except SystemExit:                # uvicorn's way of saying the port is taken; the node goes on
            pass
    thread = threading.Thread(target=run, name=f"node-api-{name}-{broker}", daemon=True)
    thread.start()
    waited = 0.0
    while waited < STARTED_WITHIN and thread.is_alive() and not server.started:
        sleep(0.05)
        waited += 0.05
    return Served(server, thread, port) if server.started else None
