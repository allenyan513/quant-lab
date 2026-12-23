"""The data node's page and API (quantlab/live/data_api.py, data_page.py): what the node is doing, and the review of the
suspect values the updates left out. The one node API that writes, so who may write is tested here."""
import json
import shutil

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from quantlab.core.settings import Settings
from quantlab.data import lock, settle
from quantlab.data import quality as Q
from quantlab.data.store import Store
from quantlab.live import data_api, data_node, data_page

DAY = pd.Timestamp("2024-09-04")
HERE = {"host": "127.0.0.1:8700", "origin": "http://127.0.0.1:8700"}


@pytest.fixture
def node(store, tmp_path):
    """A running data node on a copy of the fake data where a large company's close on DAY is halved and was left out
    by the sweep; started by "Ada". -> (settings, a browser on this machine, the company's sid)."""
    root = tmp_path / "data"
    shutil.copytree(store.root, root)
    s = Store(root)
    big = int(s.read("market_cap", where="date = '2024-09-03'").sort_values("market_cap").iloc[-1]["sid"])
    px = s.read("prices_daily", where="date >= '2024-01-01'")
    px.loc[(px["sid"] == big) & (px["date"] == DAY), ["open", "high", "low", "close"]] *= 0.5
    txn = s.begin("break it")
    txn.write("prices_daily", px)
    s = Store(root, txn.commit())
    settings = Settings(data_root=root, code_version="test")
    settle.sweep(settings, s, Q.FileReviews(settings), log=lambda m: None)
    data_node._State(settings, pid=1, started_at="2024-09-05T01:00:00Z", doing=None, waiting=None, port=8700, by="Ada").write()
    data_node.log(settings, "data node started")
    return settings, TestClient(data_api.create_app(settings), headers=HERE), big


def the_price(client) -> dict:
    [item] = [i for i in client.get("/review").json()["items"] if i["kind"] == "price"]
    return item


def body(item: dict, verdict: str, **more) -> dict:
    return {**{k: item[k] for k in ("kind", "sid", "first", "last", "reason", "symbol")}, "verdict": verdict, **more}


def by_people(settings) -> pd.DataFrame:
    t = Q.read_reviews(settings)
    return t[t["set_by"] != settle.UNJUDGED].reset_index(drop=True)


def test_the_page_shows_the_node_and_the_api_gives_the_queue_and_the_prices_around_an_item(node):
    _, client, big = node
    page = client.get("/").text
    assert "<h1>Data node</h1>" in page and "running" in page and "/assets/data_node.js" in page
    assert 'http-equiv="refresh"' not in page          # a reload would drop what a person is typing
    assert "Ada" in page and "127.0.0.1:8700, no sign-in" in page and "data node started" in page
    assert client.get("/assets/data_node.js").status_code == 200 and client.get("/health").json()["status"] == "running"

    status = client.get("/status").json()
    assert status["counts"]["left_out"] == len(client.get("/review").json()["items"]) and status["judged_waiting"] == 0
    assert status["by"] == "Ada" and status["port"] == 8700
    assert status["through"] and status["data_version"] and status["checks"] is None
    item = the_price(client)
    assert item["sid"] == big and item["first"] == item["last"] == "2024-09-04" and item["priority"] and item["reason"]
    assert "prices" not in item                         # the queue is thousands of items: prices are asked per item
    rows = client.get("/review/prices", params={k: item[k] for k in ("kind", "sid", "first", "last")}).json()["prices"]
    assert [r["date"] for r in rows if r["flagged"]] == ["2024-09-04"] and len(rows) == 7
    assert client.get("/part/top").text.startswith('<div class="head"') and "Log" in client.get("/part/bottom").text
    assert "No live node on this machine yet" in client.get("/part/nodes").text and "0 nodes" in page
    assert client.get("/part/middle").status_code == 422


def test_a_verdict_is_recorded_as_whoever_started_the_node_and_can_be_taken_back(node):
    settings, client, big = node
    item = the_price(client)
    done = client.post("/review/verdict", json=body(item, "real", note="the exchange's history has this close"))
    assert done.status_code == 200 and done.json() == {"days": 1, "by": "Ada", "takes_effect": "at the next update"}
    [row] = by_people(settings).to_dict("records")
    assert (row["kind"], row["sid"], row["day"], row["verdict"], row["set_by"]) == ("price", big, "2024-09-04", "real", "Ada")
    assert row["note"] == "the exchange's history has this close"
    assert [i for i in client.get("/review").json()["items"] if i["kind"] == "price"] == []
    assert client.get("/status").json()["judged_waiting"] == 1

    assert client.post("/review/undo", json=body(item, "real")).json()["days"] == 1
    assert by_people(settings).empty and the_price(client) == item          # back in the queue, with its reason
    assert client.post("/review/undo", json=body(item, "real")).status_code == 409      # nothing of a person's to take back

    assert client.post("/review/verdict", json=body(item, "not a stock")).status_code == 200
    assert by_people(settings)["kind"].tolist() == ["stock"] and client.get("/review").json()["items"] == []
    assert client.post("/review/undo", json=body(item, "not a stock")).status_code == 200
    assert the_price(client) == item
    assert client.post("/review/verdict", json=body(item, "maybe")).status_code == 422
    assert client.post("/review/undo", json=body({**item, "reason": ""}, "wrong")).status_code == 422


def test_a_write_is_taken_only_from_this_machines_own_page_from_a_named_judge_and_not_during_an_update(node):
    settings, client, _ = node
    item = the_price(client)
    for headers in ({"host": "127.0.0.1:8700", "origin": "https://evil.example"},      # another site's page made the browser send it
                    {"host": "evil.example", "origin": "http://evil.example"}):          # a name that only points here
        assert client.post("/review/verdict", json=body(item, "real"), headers=headers).status_code == 403
    with lock.held(settings) as got:                    # an update is running
        assert got
        refused = client.post("/review/verdict", json=body(item, "real"))
        assert refused.status_code == 409 and "running" in refused.json()["detail"]
    data_node._State(settings, **{**data_node.read_state(settings), "by": None}).write()
    refused = client.post("/review/verdict", json=body(item, "real"))
    assert refused.status_code == 409 and "git config" in refused.json()["detail"]
    assert by_people(settings).empty and the_price(client) == item
    assert "nobody: set git user.name" in client.get("/").text


def test_before_any_data_and_while_it_writes_the_page_says_so(tmp_path):
    settings = Settings(data_root=tmp_path / "data", code_version="test")
    client = TestClient(data_api.create_app(settings), headers=HERE)
    assert client.get("/review").status_code == 404 and "never started" in client.get("/").text
    data_node._State(settings, pid=1, started_at="2024-09-05T01:00:00Z", doing="first load", waiting=None, port=8700, by="Ada").write()
    data_node.log(settings, "Batch 15 (200 securities) done")
    view = data_api.view(settings)
    assert view["counts"] is None and view["through"] is None
    top = data_page.top(view)
    assert 'data-busy="1"' in top and "first load" in top and "Batch 15 (200 securities) done" in top
    data_node._State(settings, pid=1, doing=None, waiting="a data check failed, nothing was written <b>", port=8700).write()
    top = data_page.top(data_api.view(settings))
    assert "behind" in top and "nothing was written &lt;b&gt;" in top and 'data-busy="0"' in top     # escaped
    assert json.loads(client.get("/logs?n=1").text) == {"lines": [data_api._log(settings, 1)[0]]}
