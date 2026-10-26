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


# ---------------------------------------------------------------- stage 2

def test_strategies_and_their_steps(tmp_path):
    c = TestClient(create_app(Data(toy_store(tmp_path)), web_dist=None, runs_root=tmp_path / "runs"))
    names = {s["name"] for s in c.get("/api/strategies").json()}
    assert {"sue_large_caps", "roc_large_caps", "ridge_factors"} <= names
    sue = c.get("/api/strategies/sue_large_caps").json()
    assert [s["step"] for s in sue["steps"]] == ["universe", "scores", "target"]
    assert "def scores" in sue["steps"][1]["source"] and sue["params"]["min_mcap"] == 10e9
    ridge = {s["step"]: s["defined_in"] for s in c.get("/api/strategies/ridge_factors").json()["steps"]}
    assert ridge["make_model"] == "strategies.ridge_factors.RidgeFactors"
    assert ridge["scores"] == "qf.strategy.model.ModelScore"           # from its base class, not Strategy
    assert c.get("/api/strategies/nope").status_code == 404


def test_a_saved_run_reads_back_as_report_md_says(tmp_path):
    from test_analytics import run_backtest_toy
    from qf.analytics import performance as P
    run = run_backtest_toy(tmp_path)
    run.save(tmp_path / "runs")
    c = TestClient(create_app(run_data(tmp_path), web_dist=None, runs_root=tmp_path / "runs"))
    [brief] = c.get("/api/runs").json()
    assert brief["id"] == run.id and brief["strategy"] == "fixed"
    r = c.get(f"/api/runs/{run.id}").json()
    m = run.monthly
    want = P.versus(m["strategy"], m["universe_equal"])
    assert r["versus"]["universe_equal"]["active / month"] == pytest.approx(want["active / month"])
    assert r["monthly"]["month"] == [str(p) for p in m.index]
    assert r["nav"]["strategy"][0] == 1.0 and r["decisions"] == ["2024-01-31"]
    assert c.get("/api/runs/nope").status_code == 404
    assert c.get("/api/runs/..%2F..%2Fdata").status_code == 404


def run_data(tmp_path):
    from test_analytics import two_sectors
    return two_sectors(tmp_path)


def test_holdings_and_fills_on_the_real_store(store, tmp_path):
    from qf.backtest import run_backtest
    from strategies.sue_large_caps import SueLargeCaps
    data = Data(store, engine=True)
    run = run_backtest(SueLargeCaps(), "2025-01-01", "2025-03-31", data=data, save=False, register=False, analysis=False)
    run.save(tmp_path / "runs")
    c = TestClient(create_app(Data(store), web_dist=None, runs_root=tmp_path / "runs"))
    first = c.get(f"/api/runs/{run.id}/holdings?date=2025-01-31").json()
    assert sum(h["weight"] for h in first["holdings"]) == pytest.approx(1.0)
    assert {t["action"] for t in first["trades"]} == {"buy"}                     # next_close: filled a session later
    assert len(first["trades"]) == len(first["holdings"])
    last = c.get(f"/api/runs/{run.id}/holdings").json()
    assert last["date"] == "2025-03-31" and {"buy", "sell"} <= {t["action"] for t in last["trades"]}
    assert c.get(f"/api/runs/{run.id}/holdings?date=2025-02-03").status_code == 404


def test_universe_and_company_on_the_real_store(store):
    data = Data(store)
    c = TestClient(create_app(data, web_dist=None))
    status = c.get("/api/status").json()
    u = c.get("/api/universe?min_mcap=1e10").json()
    assert u["month"] == status["latest"]["month"] and u["count"] == status["latest"]["large"]
    mcaps = [x["mcap"] for x in u["companies"]]
    assert mcaps == sorted(mcaps, reverse=True)
    dgly = caps.reviews().set_index("ticker").loc["DGLY", "sid"]
    old = c.get("/api/universe?month=2021-01&min_mcap=0").json()
    assert dgly not in {x["sid"] for x in old["companies"]}                    # judged wrong: not eligible
    [hit, *_] = c.get("/api/companies?q=dell").json()
    assert hit["ticker"] == "DELL"
    co = c.get(f"/api/companies/{hit['sid']}").json()
    e = data.table("earnings")
    assert len(co["earnings"]) == int((e["sid"] == hit["sid"]).sum())
    assert co["monthly"]["month"][-1] == status["latest"]["month"] and len(co["daily"]["date"]) > 1000
    assert c.get("/api/companies/nope").status_code == 404
