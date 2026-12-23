"""The data node's HTTP API and page (Allen 2026-12-22): the first part of the management page, the review of the suspect
values the updates left out (quantlab/data/review.py), beside what the node is doing.

    GET  /                  the page (data_page.py): the node's state, the review queue, its log
    GET  /health            is the node alive: its state and last heartbeat
    GET  /status            the node (state, what it is doing, why it waits), the data (through, version), the queue's
                            counts, the verdicts no update has acted on yet, the last update's checks
    GET  /review            the review queue, high priority first: every item, without prices
    GET  /review/prices     the prices around one item (?kind=&sid=&first=&last=)
    POST /review/verdict    record a verdict on one item: real, wrong, or not a stock
    POST /review/undo       take back a verdict just given: the item is left out by default again
    GET  /logs[?n=50]       the last lines of the node's log
    GET  /docs              this list, with every field (FastAPI's)

Unlike a live node's API this one writes: a verdict goes to <data>/reviews.csv, under the data lock, by the one container
that may write the data. So it is refused while an update runs (409), and it is for this machine only: the server is
published on the laptop's 127.0.0.1, has no sign-in, and a write is taken only from this page itself (LOCAL: a request another
site's page makes a browser send is refused). Before it is reachable from anywhere else it needs a sign-in.
"""
from __future__ import annotations

import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from quantlab.core.errors import QuantLabError
from quantlab.data import notes, quality
from quantlab.data.store import Store

from . import data_node, data_page, node
from .api import ASSETS, HOST, STARTED_WITHIN, Served

LOCAL = ("127.0.0.1", "localhost", "[::1]")      # the names this server is asked by; and the only origins a write is taken from
NOT_A_STOCK = "not a stock"


class Verdict(BaseModel):
    """One item of GET /review, and what a person says of it."""
    kind: Literal["split", "cap", "price", "dividend"]
    sid: int
    first: date
    last: date
    verdict: Literal["real", "wrong", "not a stock"]
    note: str = Field("", max_length=500, description="why, or where it was confirmed; kept with the verdict")
    reason: str = Field("", max_length=500, description="undo only: the item's reason, which is written back")
    symbol: str | None = None


def create_app(settings) -> FastAPI:
    """The data node's API, read from and written to settings.data_root."""
    from quantlab.data import review  # lazy: loads pandas
    app = FastAPI(title="QuantLab data node", version="1",
                  description="What the data node is doing, and the review of the suspect values it left out.")

    def store() -> Store:
        if not (Path(settings.data_root) / "CURRENT").exists():
            raise HTTPException(404, "no data yet: the first load has not written any (GET /status says how far it is)")
        return Store(settings.data_root)

    def item(v: Verdict) -> review.Item:
        return review.Item(v.kind, v.sid, v.symbol, v.first, v.last, v.reason, left_out=True)

    def local(request: Request) -> None:
        """A write is taken only from this page: asked by a local name, and not sent by another site's page."""
        host = (request.headers.get("host") or "").rsplit(":", 1)[0]
        origin = request.headers.get("origin")
        sender = origin.split("://", 1)[-1].rsplit(":", 1)[0] if origin else None
        if host not in LOCAL or (sender is not None and sender not in LOCAL):
            raise HTTPException(403, "writes are taken only from this machine's own page")

    def write(request: Request, do) -> dict:
        local(request)
        by = data_node.read_state(settings).get("by")
        if not by:
            raise HTTPException(409, 'nobody is named as the judge: git config --global user.name "Your Name", then '
                                     "uv run ql data node start")
        try:
            return {"days": do(by), "by": by, "takes_effect": "at the next update"}
        except QuantLabError as e:            # the lock is held: an update is running
            raise HTTPException(409, str(e)) from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @app.get("/health")
    def health() -> dict:
        state = data_node.read_state(settings)
        beat = state.get("heartbeat")
        return {"status": data_node.status(settings),
                "heartbeat": datetime.fromtimestamp(float(beat), UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if beat else None}

    @app.get("/status")
    def status() -> dict:
        return view(settings)

    @app.get("/review")
    def queue() -> dict:
        s = store()
        items = review.queue(settings, s)
        return {"data_version": s.version, "swept": review.swept(settings), "counts": review.counts(items),
                "meaning": review.MEANING,
                "items": [{"kind": i.kind, "title": i.title, "sid": i.sid, "symbol": i.symbol, "first": i.first and str(i.first),
                           "last": i.last and str(i.last), "reason": i.reason, "priority": i.priority or None,
                           "left_out": i.left_out, "note_id": i.note_id} for i in items]}

    @app.get("/review/prices")
    def prices(kind: Literal["split", "cap", "price", "dividend"], sid: int, first: date, last: date) -> dict:
        if (last - first).days < 0 or (last - first).days > 4000:
            raise HTTPException(422, "last must be on or after first")
        rows = review.around(store(), review.Item(kind, sid, None, first, last, ""))
        return {"prices": [{"date": str(r.date)[:10], "close": review._num(r.close), "market_cap": review._num(r.market_cap),
                            "split_ratio": review._num(r.ratio), "dividend": review._num(r.dividend), "flagged": bool(r.flagged)}
                           for r in rows.itertuples(index=False)]}

    @app.post("/review/verdict")
    def verdict(v: Verdict, request: Request) -> dict:
        def do(by: str) -> int:
            if v.verdict == NOT_A_STOCK:
                return review.not_a_stock(settings, item(v), by, v.note)
            return review.judge(settings, item(v), v.verdict, by, v.note)
        return write(request, do)

    @app.post("/review/undo")
    def undo(v: Verdict, request: Request) -> dict:
        if not v.reason and v.verdict != NOT_A_STOCK:
            raise HTTPException(422, "reason: the item's reason, which is written back")
        return write(request, lambda by: review.undo(settings, item(v), v.verdict))

    @app.get("/logs")
    def logs(n: Annotated[int, Query(ge=1, le=5000, description="how many lines, from the end")] = 50) -> dict:
        return {"lines": _log(settings, n)}

    @app.get("/", include_in_schema=False)       # for people; not in /docs: not part of the API
    def this_node() -> HTMLResponse:
        return HTMLResponse(data_page.node(view(settings)))

    @app.get("/part/{which}", include_in_schema=False)     # the page asks for its two changing parts again (data_page.REFRESH)
    def part(which: Literal["top", "bottom"]) -> HTMLResponse:
        return HTMLResponse((data_page.top if which == "top" else data_page.bottom)(view(settings)))

    app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")
    return app


# -- What the page and GET /status show --

def view(settings, now: float | None = None) -> dict:
    """The data node in one dict: {"status", "doing", "waiting", "started_at", "by", "port", "through", "data_version",
    "data_made_at", "history_from", "due", "counts" (review.counts; None before any data), "judged_waiting", "checks"
    ({"day", "passed", "warnings": [names], "failed": [names]} or None), "live_nodes": [{"name", "broker", "status",
    "port"}], "log": [lines]}. Read from the files beside the data; nothing is fetched."""
    from quantlab.data import review  # lazy: loads pandas
    state = data_node.read_state(settings)
    out = {"status": data_node.status(settings, now), "doing": state.get("doing"), "waiting": state.get("waiting"),
           "started_at": state.get("started_at"), "by": state.get("by"), "port": state.get("port"),
           "through": None, "data_version": None, "data_made_at": None, "history_from": None,
           "due": data_node.due().isoformat(), "counts": None, "judged_waiting": 0, "checks": _checks(settings),
           "live_nodes": [{"name": n, "broker": b, "status": node.status(settings, n, broker=b),
                           "port": node.read_state(settings, n, b).get("port")} for n, b in node.nodes(settings)],
           "log": _log(settings, 12)}
    if (Path(settings.data_root) / "CURRENT").exists():
        s = Store(settings.data_root)
        through = data_node._through(settings)
        made = s.manifest.get("created_at")
        out.update(through=through, data_version=s.version, data_made_at=made,
                   history_from=s.info("calendar").get("min_date") if s.has("calendar") else None,
                   counts=review.counts(review.queue(settings, s)), judged_waiting=review.judged_since(settings, made))
    return out


def _checks(settings) -> dict | None:
    """The last update's checks (jobs/checks/: quality.record_checks), as counts and the names that did not pass."""
    last = notes.read_json(settings, f"{quality.CHECKS_DIR}/last.json", default=None)
    tries = notes.read_json(settings, f"{quality.CHECKS_DIR}/{last['day']}.json", default=[]) if last else []
    if not tries:
        return None
    checks = tries[-1]["checks"]
    return {"day": last["day"], "passed": sum(1 for c in checks if c["ok"]),
            "warnings": [c["name"] for c in checks if not c["ok"] and c["level"] == "warn"],
            "failed": [c["name"] for c in checks if not c["ok"] and c["level"] == "block"]}


def _log(settings, n: int) -> list[str]:
    f = data_node.folder(settings) / "node.log"
    return f.read_text(encoding="utf-8", errors="replace").splitlines()[-n:] if f.is_file() else []


def serve(settings, port: int, sleep=time.sleep, host: str = HOST) -> Served | None:
    """Start the API on `host`:`port` in a thread that ends with the process, as a live node does (api.serve). None when
    the port could not be taken: the node keeps the data up to date without a page, and says so."""
    server = uvicorn.Server(uvicorn.Config(create_app(settings), host=host, port=port, log_level="warning", access_log=False))

    def run() -> None:
        try:
            server.run()
        except SystemExit:                # uvicorn's way of saying the port is taken
            pass
    thread = threading.Thread(target=run, name="data-node-api", daemon=True)
    thread.start()
    waited = 0.0
    while waited < STARTED_WITHIN and thread.is_alive() and not server.started:
        sleep(0.05)
        waited += 0.05
    return Served(server, thread, port) if server.started else None
