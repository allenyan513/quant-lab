"""The local web api (qf/api): status on a made-up store and on the real one,
and the built pages served beside /api."""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qf import DataStore
from qf.api import create_app
from qf.data import caps
from qf.data.context import Data


def toy_store(tmp_path) -> DataStore:
    s = DataStore(tmp_path / "store")
    days = pd.bdate_range("2024-01-01", "2024-02-29")
    s.write("calendar", pd.DataFrame({"date": days}))
    base = {"price": 10.0, "ret": 0.0, "weightedAverageShsOut": 2e9, "dollar_volume": 1e10, "trading_days": 20,
            "sector": "Tech", "eligible": True}
    rows = []
    for month, end in (("2024-01", "2024-01-31"), ("2024-02", "2024-02-29")):
        for sid, cap in (("A", 20e9), ("B", 5e9), ("C", 20e9)):
            if sid == "C" and month == "2024-02":
                cap = 60e9                                      # 3x on a flat month: a jump to look at
            rows.append({**base, "sid": sid, "ticker": sid, "month": pd.Period(month, "M"),
                         "month_end": pd.Timestamp(end), "mcap": cap, "eligible": sid != "B" or month == "2024-02"})
    s.write("monthly", pd.DataFrame(rows))
    return s


def test_status_counts_the_store(tmp_path):
    c = TestClient(create_app(Data(toy_store(tmp_path)), web_dist=None))
    j = c.get("/api/status").json()
    assert j["sessions"] == {"first": "2024-01-01", "last": "2024-02-29", "count": 44}
    assert j["universe"] == {"month": ["2024-01", "2024-02"], "companies": [3, 3], "eligible": [2, 3], "large": [2, 2]}
    assert j["latest"]["month"] == "2024-02" and j["latest"]["large"] == 2
    assert [(x["ticker"], x["why"], x["jump_x"]) for x in j["latest"]["suspects"]] == [("C", "jump", 3.0)]
    assert {d["name"] for d in j["store"]["datasets"]} == {"calendar", "monthly"}
    assert j["store"]["version"] == DataStore(tmp_path / "store").version()


def test_status_is_cached_per_store_version(tmp_path):
    app = create_app(Data(toy_store(tmp_path)), web_dist=None)
    c = TestClient(app)
    assert c.get("/api/status").json() == c.get("/api/status").json()
    assert list(app.state.status_cache) == [app.state.data.store.version()]


def test_pages_are_served_beside_the_api(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id=root></div>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    c = TestClient(create_app(Data(toy_store(tmp_path)), web_dist=dist))
    assert c.get("/").text.startswith("<!doctype html>")
    assert c.get("/backtests/some-run").text.startswith("<!doctype html>")    # a client-side route
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert c.get("/api/nope").status_code == 404


def test_status_on_the_real_store_matches_check_caps(store):
    data = Data(store)
    j = TestClient(create_app(data, web_dist=None)).get("/api/status").json()
    m = data.table("monthly")
    latest = m["month"].max()
    now = m[m["month"] == latest]
    assert j["latest"]["month"] == str(latest)
    assert j["latest"]["large"] == int((now["eligible"] & (now["mcap"] >= 10e9)).sum())
    assert [x["sid"] for x in j["latest"]["suspects"]] == caps.suspects(m, latest)["sid"].tolist()
    assert j["sessions"]["last"] == f"{data.calendar.sessions()[-1]:%Y-%m-%d}"
