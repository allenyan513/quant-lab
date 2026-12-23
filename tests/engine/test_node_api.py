"""A node's HTTP API (quantlab/live/api.py, 2026-12-21): read-only, one per node, on 127.0.0.1 and the node's own port. It
answers from the files the node writes, so these tests let a trader write them and ask. On IBKR: test_live.py."""
import json
import os
import shutil
import socket
import time
import urllib.request
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from quantlab.cli import main
from quantlab.core.settings import Settings
from quantlab.engine import registry
from quantlab.live import api, data_api, data_page, node, page, paper, trade, view

D0, D1 = date(2024, 12, 2), date(2024, 12, 3)
EVENING = {d: datetime(d.year, d.month, d.day, 23, 0, tzinfo=UTC) for d in (D0, D1)}

CODE = """from quantlab.strategy import *

class Daily(Algorithm):
    def initialize(self):
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)
    def morning(self):
        self.market_order(self.spy, 2, tag="morning")
"""


@pytest.fixture
def settings(tmp_path):
    return Settings(data_root=tmp_path / "data", code_version="test")


@pytest.fixture
def traded(settings, tmp_path, monkeypatch, cut):
    """The strategy "daily" after two evenings on the simulated broker: 2 SPY bought at D1's open, 2 more waiting."""
    root = tmp_path / "strategies"
    (root / "daily").mkdir(parents=True)
    (root / "daily" / "main.py").write_text(CODE)
    (root / "daily" / "config.json").write_text("{}")
    monkeypatch.setattr(registry, "STRATEGIES", root)
    trader = paper.Trader(settings)
    s = paper.PaperStrategy("daily", root / "daily", registry.code_fingerprint(root / "daily") or "")
    try:
        for day in (D0, D1):
            trader.tick(cut(day), s, day, now=EVENING[day])
    finally:
        trader.close()
    node._write_state(settings, "daily", pid=os.getpid(), every=600, heartbeat=time.time(), port=8701,
                      last_result={"state": "done", "detail": "1 day written", "latest": "2024-12-03"})
    return TestClient(api.create_app(settings, "daily"))


def test_status_says_what_the_node_is_doing(traded):
    assert traded.get("/health").json()["status"] == "running"
    got = traded.get("/status").json()
    assert (got["name"], got["broker"], got["status"], got["every"], got["port"]) == ("daily", "sim", "running", 600, 8701)
    assert got["last_result"]["detail"] == "1 day written"
    assert got["account"]["id"] == "a1" and got["account"]["latest"] == "2024-12-03"
    assert got["account"]["next_open"] == "2024-12-04" and got["account"]["segment"]["n"] == 1
    assert got["code"] and got["data_version"]


def test_the_account_its_orders_fills_and_days(traded, settings):
    acct = traded.get("/account").json()
    last = paper.read_day(settings.data_root, "daily", "a1", D1)
    assert acct["day"] == "2024-12-03" and acct["equity"] == last["equity"] and acct["cash"] == last["cash"]
    assert [(p["symbol"], p["quantity"]) for p in acct["positions"]] == [("SPY", 2)]
    assert acct["starting_cash"] == 100_000.0 and acct["broker"] is None and "Total Return" in acct["statistics"]

    orders = traded.get("/orders").json()
    assert (orders["day"], orders["open"], orders["sent"]) == ("2024-12-03", "2024-12-04", None)
    assert [(o["symbol"], o["quantity"]) for o in orders["orders"]] == [("SPY", 2)]
    assert traded.get("/orders", params={"day": "2024-12-02"}).json()["open"] == "2024-12-03"

    fills = traded.get("/fills").json()
    assert fills["total"] == 1 and (fills["orders"][0]["day"], fills["orders"][0]["quantity"]) == ("2024-12-03", 2)
    assert traded.get("/fills", params={"symbol": "QQQ"}).json()["total"] == 0

    days = traded.get("/days").json()
    assert [d["day"] for d in days["days"]] == ["2024-12-02", "2024-12-03"] and days["latest"] == "2024-12-03"


def test_the_log_and_what_is_not_there(traded, settings):
    (node.folder(settings, "daily") / "node.log").write_text("one\ntwo\nthree\n")
    assert traded.get("/logs", params={"n": 2}).json()["lines"] == ["two", "three"]
    assert traded.get("/orders", params={"day": "2024-11-29"}).status_code == 404        # a day the account does not have
    assert traded.get("/fills", params={"limit": 0}).status_code == 422
    assert "/account" in traded.get("/openapi.json").json()["paths"]                    # /docs has something to show


def test_a_node_with_no_account_yet_says_so(settings):
    client = TestClient(api.create_app(settings, "daily"))
    assert client.get("/health").json()["status"] == "never started"
    assert client.get("/status").json()["account"] is None
    got = client.get("/account")
    assert got.status_code == 404 and "no account on sim yet" in got.json()["detail"]


def test_the_api_only_reads(traded, settings):
    before = {f: f.read_bytes() for f in sorted(settings.data_root.rglob("*")) if f.is_file()}
    for path in ("/health", "/status", "/account", "/orders", "/fills", "/days", "/logs"):
        assert traded.get(path).status_code == 200
        assert traded.post(path).status_code == 405 and traded.delete(path).status_code == 405
    assert {f: f.read_bytes() for f in sorted(settings.data_root.rglob("*")) if f.is_file()} == before


def test_each_node_gets_its_own_port(settings):
    first = node.free_port(settings, "one")
    assert first >= node.FIRST_PORT
    node._write_state(settings, "one", port=first)
    second = node.free_port(settings, "two")
    assert second != first                                                   # another node has recorded the first
    assert node.free_port(settings, "one") == first                          # a node keeps its port from one start to the next
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:             # another program took it meanwhile
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", first))
        s.listen()
        assert node.free_port(settings, "one") != first


def test_the_node_serves_its_api_while_it_runs(settings, monkeypatch):
    """The real thing: node.run starts the server in a thread, a request over HTTP is answered, and it ends with the loop."""
    port, seen = node.free_port(settings, "daily"), {}

    def tick(s, name, trader):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
            seen.update(json.loads(r.read()))
        (node.folder(settings, name) / "stop").touch()
        return {"state": "skipped", "detail": "nothing new", "latest": None}
    monkeypatch.setattr(node, "tick", tick)
    monkeypatch.setattr(node, "follow", lambda *a, **k: None)
    node.run(settings, "daily", every=60, sleep=lambda s: None, port=port)
    assert seen["name"] == "daily" and seen["status"] == "running"
    log = (node.folder(settings, "daily") / "node.log").read_text(encoding="utf-8")
    assert f"API at http://127.0.0.1:{port}" in log and node.read_state(settings, "daily")["port"] == port
    assert node.free_port(settings, "daily") == port                         # let go of: the next start gets it again


def test_a_port_another_program_has_does_not_stop_the_node(settings, monkeypatch):
    monkeypatch.setattr(node, "follow", lambda *a, **k: None)

    def tick(s, name, trader):
        (node.folder(settings, name) / "stop").touch()
        return {"state": "skipped", "detail": "nothing new", "latest": None}
    monkeypatch.setattr(node, "tick", tick)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        node.run(settings, "daily", every=60, sleep=lambda s: None, port=s.getsockname()[1])
    log = (node.folder(settings, "daily") / "node.log").read_text(encoding="utf-8")
    assert "the node trades on without it" in log and node.read_state(settings, "daily")["port"] is None


def test_ql_live_list_shows_the_port(traded, settings, monkeypatch, capsys):
    monkeypatch.setattr("quantlab.core.settings.load", lambda: settings)
    assert main(["live", "list"]) == 0
    out = capsys.readouterr().out
    assert "API" in out.splitlines()[0] and ":8701" in out.splitlines()[1]


# -- The page a node serves beside its API (page.py, view.py; 2026-12-22) --

def test_a_node_serves_its_own_page(traded, settings):
    node.log(settings, "daily", "a line with <b>markup</b> & more")
    got = traded.get("/")
    html = got.text
    assert got.status_code == 200 and got.headers["content-type"].startswith("text/html")
    assert "<h1>daily</h1>" in html and ">sim</span>" in html and ">running</span>" in html
    for title in ("Equity against SPY", "What happens next", "Positions", "Next open", "Fills", "Days", "Log", "Segments"):
        assert title in html
    assert "Market on open" in html and "morning" in html             # the order waiting for the next open, and its tag
    assert "data through 2024-12-03 · next open 2024-12-04" in html
    assert "&lt;b&gt;markup&lt;/b&gt; &amp; more" in html and "<b>markup" not in html     # what a file says is escaped
    assert "https://" not in html                                   # nothing is fetched from the internet
    assert traded.get("/assets/node.css").status_code == 200
    for font in ("Geist", "BricolageGrotesque", "JetBrainsMono"):
        assert traded.get(f"/assets/fonts/{font}-Variable.woff2").status_code == 200
    assert "/" not in traded.get("/openapi.json").json()["paths"]             # a page, not part of the API


def test_the_figures_of_a_page_are_the_accounts(traded, settings):
    account, days = traded.get("/account").json(), traded.get("/days").json()["days"]
    row = view.summary(settings, "daily", "sim")
    assert row["status"] == "running" and row["port"] == 8701
    assert row["equity"] == account["equity"] and row["return"] == pytest.approx(account["equity"] / 100_000 - 1)
    assert row["benchmark_return"] == pytest.approx(days[-1]["benchmark"] / days[0]["benchmark"] - 1)
    one = view.one(settings, "daily", "sim")
    assert [d["day"] for d in one["days"]] == [d["day"] for d in reversed(days)]       # newest first
    assert one["curve"][0]["benchmark"] == pytest.approx(100_000) and one["curve"][0]["equity"] == 100_000
    assert one["fills_total"] == 1 and one["fills"][0]["symbol"] == "SPY" and one["days"][0]["positions"] == 1
    assert page.money(account["equity"]) in traded.get("/").text


def test_a_node_shows_only_itself(traded, settings):
    """Allen 2026-12-22: which nodes there are is Docker's list; a page of all of them is for a manager of nodes, later."""
    node._write_state(settings, "other", "ibkr", pid=os.getpid(), every=600, heartbeat=time.time(), port=8702)
    assert "other" not in traded.get("/").text
    assert traded.get("/nodes").status_code == 404 and traded.get("/nodes/other/ibkr").status_code == 404


def test_a_page_says_why_a_node_is_not_simply_running(traded, settings):
    node._write_state(settings, "daily", waiting="the data ends 2024-12-03: waiting for the data node to write 2024-12-04")
    html = traded.get("/").text
    assert ">waiting for data</span>" in html and "waiting for the data node to write 2024-12-04" in html
    assert traded.get("/status").json()["waiting"].startswith("the data ends 2024-12-03")
    node._write_state(settings, "daily", pid=None, waiting=None, failed="KeyError: 'rsi_5'")
    html = traded.get("/").text
    assert ">failed</span>" in html and "KeyError: &#x27;rsi_5&#x27;" in html and "uv run ql live start daily" in html


def test_a_node_with_no_account_yet_still_has_a_page(settings):
    node._write_state(settings, "daily", pid=os.getpid(), every=600, heartbeat=time.time(), port=8701)
    client = TestClient(api.create_app(settings, "daily"))
    assert "No account yet" in client.get("/").text


def test_the_page_only_reads(traded, settings):
    before = {f: f.read_bytes() for f in sorted(settings.data_root.rglob("*")) if f.is_file()}
    assert traded.get("/").status_code == 200 and traded.post("/").status_code == 405
    assert {f: f.read_bytes() for f in sorted(settings.data_root.rglob("*")) if f.is_file()} == before


def test_on_ibkr_the_page_says_what_was_sent_and_what_ibkr_said(traded, settings):
    sim, there = settings.data_root / paper.home("daily"), settings.data_root / paper.home("daily", trade.IBKR)
    shutil.copytree(sim, there)                                     # the same account, as the IBKR node would keep it
    last = there / "a1" / f"{D1}.json"
    doc = json.loads(last.read_text())
    last.write_text(json.dumps({**doc, "broker": {"account": "DU1234567", "net_liq": 100_010.0, "cash": 99_000.0},
                                "warnings": ["AAPL 240119C (OPT, USD) 1: not a US stock, left alone"]}))
    order = doc["open_orders"][0]
    record = trade.sent_path(settings.data_root, "daily", date(2024, 12, 4))
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"format": 1, "sent_at": "2024-12-04T02:12:40Z", "skipped": [], "orders": [
        {**order, "conid": 756733, "ib_order_id": 418, "status": "PreSubmitted", "error": None, "note": ""}]}))
    node._write_state(settings, "daily", trade.IBKR, pid=os.getpid(), every=600, heartbeat=time.time(), port=8702)
    html = TestClient(api.create_app(settings, "daily", trade.IBKR)).get("/").text
    assert "Sent to IBKR" in html and "02:12:40Z · id 418" in html and "PreSubmitted" in html
    assert "DU•••••67 (paper)" in html and "DU1234567" not in html          # the account number is not shown whole
    assert "1 of 1" in html and "not a US stock, left alone" in html
    record.unlink()
    assert "Not sent to IBKR yet" in TestClient(api.create_app(settings, "daily", trade.IBKR)).get("/").text


def test_the_data_nodes_page_lists_every_node_and_says_what_each_is_doing(traded, settings):
    """Shown only (2026-12-23): the data node's page has no button that starts or stops a node."""
    [row] = view.every(settings)
    assert (row["name"], row["broker"], row["status"], row["port"], row["latest"]) == ("daily", "sim", "running", 8701, "2024-12-03")
    assert row["orders"] == 1 and row["now"] == "1 day written" and row["command"] is None and row["equity"]
    html = data_page.nodes({"live_nodes": [row]})
    assert "1 node · 1 running · simulated $" in html and '<a href="http://127.0.0.1:8701/">Its page :8701' in html
    assert "1 order<" in html and "pill-up" in html and "<button" not in html and "uv run ql live stop" in html

    node._write_state(settings, "daily", waiting="the data is at 2024-12-03: waiting for the data node <b>")
    [row] = view.every(settings)
    assert row["status"] == view.WAITING and "pill-warn" in data_page.nodes({"live_nodes": [row]})
    assert "waiting for the data node &lt;b&gt;" in data_page.nodes({"live_nodes": [row]})      # escaped

    node._write_state(settings, "daily", pid=None, waiting=None, failed="KeyError: 'rsi_14'", stopped_at="2024-12-04T01:00:00Z")
    [row] = view.every(settings)
    assert (row["status"], row["now"], row["command"], row["port"]) == ("failed", "KeyError: 'rsi_14'", "uv run ql live logs daily", None)
    html = data_page.nodes({"live_nodes": [row]})
    assert "pill-down" in html and "no page" in html and "1 node · 0 running" in html

    node._write_state(settings, "daily", failed=None)
    [row] = view.every(settings)
    assert (row["status"], row["now"], row["command"]) == ("stopped", "stopped 2024-12-04; its account stays", "uv run ql live start daily")
    node._write_state(settings, "daily", pid=1, container="ql-daily-sim", heartbeat=0)
    [row] = view.every(settings)
    assert row["status"] == "crashed" and "Docker is not running" in row["now"]

    client = TestClient(data_api.create_app(settings), headers={"host": "127.0.0.1:8700"})
    assert client.get("/status").json()["live_nodes"][0]["name"] == "daily"
    assert "Live nodes" in client.get("/part/nodes").text and 'id="nodes"' in client.get("/").text
