"""The local web api (qf/api): status on a made-up store and on the real one,
and the built pages served beside /api."""

import json

import numpy as np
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
    assert [s["step"] for s in sue["steps"]] == ["select", "update", "create_targets"]
    assert "def update" in sue["steps"][1]["source"] and sue["params"]["min_mcap"] == 10e9
    ridge = {s["step"]: s["defined_in"] for s in c.get("/api/strategies/ridge_factors").json()["steps"]}
    assert ridge["make_model"] == "strategies.ridge_factors.RidgeFactors"
    assert ridge["update"] == "qf.strategy.model.ModelScore"           # from its base class, not Strategy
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
    # Its size tier: rank among each month's eligible companies (not the wrong caps), counted here independently.
    m = data.table("monthly")
    ok = m[m["eligible"].fillna(False).astype(bool)]
    dell = ok[ok["sid"] == hit["sid"]].set_index("month")["mcap"]
    want = [int((ok.loc[ok["month"] == mo, "mcap"] > v).sum()) + 1 for mo, v in dell.items()]
    got = pd.Series(co["monthly"]["cap_rank"], index=co["monthly"]["month"]).reindex([str(x) for x in dell.index])
    assert len(want) > 80 and got.tolist() == want                          # DELL: 93 months since 2018
    assert co["monthly"]["tier"][-1] == "large"
    assert c.get("/api/companies/nope").status_code == 404


# ---------------------------------------------------------------- stage 3: backtests from the pages

def test_a_backtest_request_is_checked_before_it_is_queued(tmp_path):
    app = create_app(Data(toy_store(tmp_path)), web_dist=None, runs_root=tmp_path / "runs")
    c = TestClient(app)
    ok = {"strategy": "sue_large_caps", "start": "2024-01-01", "end": "2024-02-29"}
    assert c.get("/api/backtests/options").json() == {
        "fills": ["same_close", "next_close", "next_open"], "costs": ["size", "none"], "engines": ["loop", "fast"],
        "sessions": {"first": "2024-01-01", "last": "2024-02-29"}}
    assert c.post("/api/backtests", json={**ok, "strategy": "nope"}).status_code == 404
    assert c.post("/api/backtests", json={**ok, "start": "2024-1-1"}).status_code == 422
    assert c.post("/api/backtests", json={**ok, "start": "2024-03-01"}).status_code == 422
    assert c.post("/api/backtests", json={**ok, "fill": "tomorrow"}).status_code == 422
    assert c.post("/api/backtests", json={**ok, "costs": "half"}).status_code == 422
    app.state.code_stamp = 0.0                                           # as if qf/ was edited after start
    assert c.post("/api/backtests", json=ok).status_code == 409
    assert c.get("/api/jobs").json() == []


def test_the_command_line_a_page_stands_for():
    from qf.api.backtests import BacktestIn, command
    b = BacktestIn(strategy="sue_large_caps", start="2023-01-01", end="2026-08-31")
    assert command(b) == "python -m qf backtest sue_large_caps --start 2023-01-01 --end 2026-08-31"
    b = BacktestIn(strategy="x", start="2023-01-01", end="2024-01-01", fill="next_open", costs="none", engine="fast",
                   label="gross, 1 year")
    assert command(b).endswith("--fill next_open --costs none --engine fast --label 'gross, 1 year'")


def test_jobs_run_one_at_a_time_and_keep_their_errors():
    from qf.api.jobs import Jobs
    jobs, seen = Jobs(), []
    a = jobs.submit("test", {}, "a", lambda: seen.append("a") or {"n": 1})
    b = jobs.submit("test", {}, "b", lambda: 1 / 0)
    assert jobs.wait(a.id).result == {"n": 1} and jobs.wait(b.id).status == "failed"
    assert "ZeroDivisionError" in b.error and b.seconds is not None
    assert [j.id for j in jobs.all()] == sorted([a.id, b.id], reverse=True)


def test_a_backtest_started_on_a_page_is_the_command_lines(store, tmp_path, registry):
    """Web design (#84) stage 3: the same run and the same registered version."""
    from qf.backtest import COSTS, run_backtest
    from qf.runs import Registry
    from strategies.sue_large_caps import SueLargeCaps
    data = Data(store, engine=True)
    app = create_app(data, web_dist=None, runs_root=tmp_path / "runs")
    c = TestClient(app)
    job = c.post("/api/backtests", json={"strategy": "sue_large_caps", "start": "2025-01-01", "end": "2025-06-30"})
    assert job.status_code == 202
    done = app.state.jobs.wait(job.json()["id"])
    assert done.status == "done", done.error
    j = c.get(f"/api/jobs/{done.id}").json()
    assert j["command"] == "python -m qf backtest sue_large_caps --start 2025-01-01 --end 2025-06-30"
    page = c.get(f"/api/runs/{j['result']['run']}").json()                # saved where the pages read runs

    # What `python -m qf backtest sue_large_caps --start 2025-01-01 --end 2025-06-30` calls.
    cli = run_backtest(SueLargeCaps(), "2025-01-01", "2025-06-30", costs=COSTS["size"](), fill=None, engine="loop",
                       label="", data=data, save=False)
    assert page["monthly"]["strategy"] == pytest.approx(cli.monthly["strategy"].tolist())
    assert cli.trials["version"] == j["result"]["version"]
    entries = Registry(registry).entries("sue_large_caps", "backtest")
    assert [e["version"] for e in entries] == [j["result"]["version"]] * 2
    assert {k: v for k, v in page["config"].items() if k != "created"} == \
        {k: v for k, v in json.loads(json.dumps(cli.config, default=str)).items() if k != "created"}


# ---------------------------------------------------------------- stage 3: factor research

def test_factors_are_listed_with_what_the_registry_remembers(tmp_path, registry):
    from qf.data.fundamentals import FACTORS as P8
    from qf.runs import Registry
    Registry(registry).record({"id": "x", "kind": "study", "family": "roa", "version": "v1",
                               "config": {"start": "2021-01-01", "end": "2026-08-31", "universe": "qf"},
                               "results": {"large": {"IC": 0.01, "NW t": 1.2, "months": 68}}})
    c = TestClient(create_app(Data(toy_store(tmp_path)), web_dist=None))
    fs = {f["name"]: f for f in c.get("/api/factors").json()}
    assert set(fs) == {"sue", *P8}
    assert fs["roa"]["studies"] == 1 and fs["roa"]["last"]["results"]["large"]["IC"] == 0.01
    assert c.get("/api/factors/roa").json()["history"][0]["version"] == "v1"
    assert c.get("/api/factors/nope").status_code == 404
    ok = {"start": "2021-01-01", "end": "2026-08-31"}
    assert c.post("/api/factors/nope/study", json=ok).status_code == 404
    assert c.post("/api/factors/roa/study", json={**ok, "universe": "p7"}).status_code == 422
    assert c.post("/api/factors/roa/study", json={**ok, "end": "2020-01-01"}).status_code == 422


def test_sue_studied_on_a_page_is_p10s(store, tmp_path, registry):
    """Web design (#84) stage 3 (#43): SUE as P10 / M3 measured it, by the page's size tiers.
    P10's $10B+ figure is pinned on study() itself (test_research.py); the page shows rank tiers."""
    from qf.runs import Registry
    app = create_app(Data(store, engine=True), web_dist=None, runs_root=tmp_path / "runs")
    c = TestClient(app)
    job = c.post("/api/factors/sue/study", json={"start": "2021-01-01", "end": "2026-08-31", "universe": "p6"})
    done = app.state.jobs.wait(job.json()["id"])
    assert done.status == "done", done.error
    r = done.result
    t = {x["universe"]: x for x in r["table"]}
    assert list(t) == ["all", "large", "mid", "small"] and list(r["universes"]) == list(t)
    assert t["all"]["IC"] == pytest.approx(0.026, abs=0.001) and t["all"]["NW t"] == pytest.approx(5.2, abs=0.2)
    assert 450 < t["large"]["stocks / month"] <= 500                     # the top 500, less the ones with no SUE
    big = r["universes"]["large"]
    assert big["ic"]["month"][0] == "2021-01" and len(big["ic"]["ic"]) == 68
    assert [q["q"] for q in big["fifths"]] == ["Q1", "Q2", "Q3", "Q4", "Q5", "Q5-Q1"]
    assert [d["horizon"] for d in big["decay"]] == ["1m", "3m", "6m", "12m"]
    assert done.command == "python -m qf study sue --start 2021-01-01 --end 2026-08-31 --universe p6"
    [e] = Registry(registry).entries("sue", "study")
    assert e["version"] == r["version"] and e["config"]["universe"] == "p6"


def test_a_factor_study_on_a_page_is_that_factor_alone(store, tmp_path):
    """No SUE alongside (the correlation with SUE was dropped): one factor, one study."""
    app = create_app(Data(store, engine=True), web_dist=None, runs_root=tmp_path / "runs")
    c = TestClient(app)
    job = c.post("/api/factors/earnings_yield/study", json={"start": "2024-01-01", "end": "2025-12-31"})
    done = app.state.jobs.wait(job.json()["id"])
    assert done.status == "done", done.error
    assert done.result["factor"] == "earnings_yield" and "sue_corr" not in done.result["universes"]["all"]


# ---------------------------------------------------------------- stage 3: data quality

@pytest.fixture
def reviews_copy(tmp_path, monkeypatch):
    """The pages write verdicts into a copy, never into qf/data/cap_reviews.csv."""
    f = tmp_path / "cap_reviews.csv"
    f.write_text(caps.REVIEWS.read_text())
    monkeypatch.setattr(caps, "REVIEWS", f)
    return f


def test_a_verdict_written_on_the_page_silences_check_caps(store, reviews_copy):
    """Web design (#84) stage 3 (#44): the line a person would write, and
    `qf data check-caps` stops flagging the company."""
    from test_caps import well_formed
    app = create_app(Data(store), web_dist=None)
    c = TestClient(app)
    before = c.get("/api/caps/suspects?month=2025-09").json()
    crcl = next(s for s in before["suspects"] if s["ticker"] == "CRCL")
    assert crcl["why"] == "jump" and before["counts"]["2025-09"] == len(before["suspects"])
    old = app.state.data
    w = c.post("/api/caps/reviews", json={"sid": crcl["sid"], "first": "2025-09", "last": "2025-09", "verdict": "real",
                                          "reason": "real; newly listed in 2025-06, the cap grew with the price"})
    assert w.status_code == 201
    assert w.json()["line"] == f'{crcl["sid"]},CRCL,2025-09,2025-09,real,' \
                               '"real; newly listed in 2025-06, the cap grew with the price"\n'
    well_formed(caps.reviews(reviews_copy))
    assert app.state.data is not old                                      # the pages start from the new verdicts
    after = c.get("/api/caps/suspects?month=2025-09").json()
    assert "CRCL" not in {s["ticker"] for s in after["suspects"]}
    m = store.read("monthly")
    assert "CRCL" not in set(caps.suspects(m, "2025-09")["ticker"])      # what check-caps prints
    again = c.post("/api/caps/reviews", json={"sid": crcl["sid"], "first": "2025-08", "verdict": "wrong", "reason": "x"})
    assert again.status_code == 409 and "overlaps" in again.json()["detail"]
    reviews_copy.write_text(reviews_copy.read_text() + "\n")             # edited by hand behind the page's back
    assert c.post("/api/caps/reviews", json={"sid": crcl["sid"], "first": "2026-01", "verdict": "real",
                                             "reason": "x"}).status_code == 409


def test_the_review_table_and_bad_requests(store, reviews_copy):
    c = TestClient(create_app(Data(store), web_dist=None))
    r = c.get("/api/caps/reviews").json()
    assert len(r["reviews"]) == len(caps.reviews()) and r["checks"]["jump_x"] == caps.JUMP_X
    assert r["reasons"][0] == "a later share count or split-adjusted price; really under $5B"
    assert {"DGLY"} <= {x["ticker"] for x in r["reviews"] if x["verdict"] == "wrong"}
    ok = {"sid": r["reviews"][0]["sid"], "first": "2030-01", "verdict": "real", "reason": "x"}
    assert c.post("/api/caps/reviews", json={**ok, "sid": "nope"}).status_code == 404
    assert c.post("/api/caps/reviews", json={**ok, "first": "2030-1"}).status_code == 422
    assert c.post("/api/caps/reviews", json={**ok, "verdict": "maybe"}).status_code == 422
    assert c.get("/api/caps/suspects?month=1990-01").status_code == 404
    assert reviews_copy.read_text() == caps.REVIEWS.read_text()           # nothing was written


def spiky_store(tmp_path) -> DataStore:
    """toy_store plus daily closes: C ($20B) drops 100 -> 50 on 2024-02-14 and is back at 90 the next day;
    D, with no monthly row (so no size), does the same on 2024-02-21; A is flat."""
    s = toy_store(tmp_path)
    days = s.read("calendar")["date"]
    rows = []
    for sid, day in (("A", None), ("C", "2024-02-14"), ("D", "2024-02-21")):
        close = pd.Series(100.0, index=days)
        if day:
            i = days.searchsorted(pd.Timestamp(day))
            close.iloc[i], close.iloc[i + 1:] = 50.0, 90.0
        rows.append(pd.DataFrame({"sid": sid, "date": days, "ticker": sid, "adj_open": close.to_numpy(),
                                  "adj_high": close.to_numpy(), "adj_low": close.to_numpy(),
                                  "adj_close": close.to_numpy(), "volume": 1e6,
                                  "ret": close.pct_change().to_numpy()}))
    s.write("prices_daily", pd.concat(rows, ignore_index=True))
    s.write("securities", pd.DataFrame({"sid": ["A", "B", "C", "D"], "ticker": ["A", "B", "C", "D"],
                                        "name": ["Aco", "Bco", "Cco", "Dco"], "sector": "Tech"}))
    return s


@pytest.fixture
def price_reviews_copy(tmp_path, monkeypatch):
    """The pages write price verdicts into a copy, never into qf/data/price_reviews.csv."""
    from qf.data import spikes
    f = tmp_path / "price_reviews.csv"
    f.write_text(spikes.REVIEWS.read_text())
    monkeypatch.setattr(spikes, "REVIEWS", f)
    return f


def test_a_price_verdict_written_on_the_page_blanks_the_print_and_silences_check_prices(tmp_path, price_reviews_copy):
    """#77: the spikes check-prices lists, a verdict written as a person would,
    and Data(universe="qf") reloaded with that close blanked."""
    from qf.data import spikes
    app = create_app(Data(spiky_store(tmp_path)), web_dist=None)
    c = TestClient(app)
    j = c.get("/api/prices/suspects").json()
    assert (j["since"], j["last"]) == ("2024-01-30", "2024-02-29")          # 30 days before the last session
    [s] = j["suspects"]                                                      # D has no size: left out at $1B+
    assert (s["ticker"], s["name"], s["date"]) == ("C", "Cco", "2024-02-14")
    # 100 -> 50 -> 90: -50%, then +80%
    assert (s["before"], s["adj_close"], s["after"]) == (100.0, 50.0, 90.0)
    assert s["ret"] == pytest.approx(-0.5) and s["next_ret"] == pytest.approx(0.8)
    every = c.get("/api/prices/suspects?all=1").json()
    assert [x["ticker"] for x in every["suspects"]] == ["C", "D"] and every["min_mcap"] is None
    late = c.get("/api/prices/suspects?since=2024-02-15&all=1").json()
    assert [x["ticker"] for x in late["suspects"]] == ["D"]                  # C's jump is before `since`

    old = app.state.data
    w = c.post("/api/prices/reviews", json={"sid": "C", "date": "2024-02-14", "verdict": "wrong",
                                            "reason": "wrong; IBKR closed near 100, no news"})
    assert w.status_code == 201
    assert w.json() == {"line": 'C,C,2024-02-14,wrong,"wrong; IBKR closed near 100, no news"\n',
                        "file": "qf/data/price_reviews.csv"}
    assert price_reviews_copy.read_text().endswith(w.json()["line"])
    assert app.state.data is not old                                         # the pages start from the new verdict
    p = app.state.data.table("prices_daily").query("sid == 'C'").set_index("date")
    assert np.isnan(p.at[pd.Timestamp("2024-02-14"), "adj_close"])
    assert p.loc["2024-02-14":"2024-02-15", "ret"].isna().all()
    assert c.get("/api/prices/suspects").json()["suspects"] == []
    assert [x["ticker"] for x in c.get("/api/prices/reviews").json()["reviews"]] == ["C"]
    assert spikes.suspects(app.state.data.store.read("prices_daily"), since="2024-01-30").ticker.tolist() == ["D"]

    again = c.post("/api/prices/reviews", json={"sid": "C", "date": "2024-02-14", "verdict": "real", "reason": "x"})
    assert again.status_code == 409 and "already has" in again.json()["detail"]
    price_reviews_copy.write_text(price_reviews_copy.read_text() + "\n")     # edited by hand behind the page's back
    assert c.post("/api/prices/reviews", json={"sid": "D", "date": "2024-02-21", "verdict": "real",
                                               "reason": "x"}).status_code == 409


def test_price_review_bad_requests(tmp_path, price_reviews_copy):
    c = TestClient(create_app(Data(spiky_store(tmp_path)), web_dist=None))
    before = price_reviews_copy.read_text()
    r = c.get("/api/prices/reviews").json()
    assert r["reviews"] == [] and r["checks"]["spike"] == 0.4 and r["checks"]["look_back"] == 30
    ok = {"sid": "C", "date": "2024-02-14", "verdict": "wrong", "reason": "x"}
    assert c.post("/api/prices/reviews", json={**ok, "sid": "nope"}).status_code == 404
    assert c.post("/api/prices/reviews", json={**ok, "date": "2024-2-14"}).status_code == 422
    assert c.post("/api/prices/reviews", json={**ok, "date": "2024-02-30"}).status_code == 422
    assert c.post("/api/prices/reviews", json={**ok, "verdict": "maybe"}).status_code == 422
    assert c.post("/api/prices/reviews", json={**ok, "reason": "  "}).status_code == 422
    assert c.get("/api/prices/suspects?since=2024-1-30").status_code == 422
    assert price_reviews_copy.read_text() == before                         # nothing was written


# ---------------------------------------------------------------- stage 3: paper trading

def test_the_paper_pages_follow_a_ledger_from_its_first_decision(tmp_path, monkeypatch):
    from qf.api import shadow as page
    from qf.live import paper
    from qf.live.ledger import Ledger
    from test_paper import Pick, market
    monkeypatch.setattr(page, "found", lambda: {"pick": Pick})
    data = market(tmp_path).replace(securities=pd.DataFrame({"sid": ["A", "B", "C"], "ticker": ["A", "B", "C"],
                                                             "name": ["Aco", "Bco", "Cco"], "sector": "Tech"}))
    root = tmp_path / "ledger"
    c = TestClient(create_app(data, web_dist=None, ledger_root=root))
    [none] = c.get("/api/shadow").json()["strategies"]
    assert not none["ledger"] and none["next"]["commands"][-1] == "python -m qf shadow run pick"
    assert c.get("/api/shadow/pick").status_code == 404

    led = Ledger("pick", root=root)
    paper.run(Pick(), "2024-01-31", data=data, ledger=led)
    [p] = c.get("/api/shadow").json()["strategies"]
    assert p["pending"] == "2024-01-31" and p["next"]["commands"] == ["python -m qf shadow mark pick"]
    paper.mark(Pick(), data.calendar.last, data=data, ledger=led)
    [p] = c.get("/api/shadow").json()["strategies"]
    assert p["pending"] is None and p["decisions"] == 1 and p["next"]["commands"][-1] == "python -m qf shadow run pick"
    j = c.get("/api/shadow/pick").json()
    assert {x["ticker"] for x in j["positions"]} == {"A", "B"} and j["positions"][0]["name"] in {"Aco", "Bco"}
    assert sum(x["weight"] for x in j["positions"]) == pytest.approx(1 - j["state"]["cash"] / j["state"]["nav"])
    assert j["decisions"] == [{"date": "2024-01-31", "orders": 2, "buys": 2, "sells": 0, "fills": 2,
                               "filled": "2024-02-01"}]
    assert j["compare"]["date"][0] == "2024-01-31" and j["compare"]["paper"][0] == 1.0
    assert j["compare"]["paper"][-1] == pytest.approx(j["compare"]["backtest"][-1], rel=1e-2)
    d = c.get("/api/shadow/pick/decisions/2024-01-31").json()
    assert d["check"]["same"] == 1.0 and len(d["fills"]) == 2 and {o["side"] for o in d["orders"]} == {"BUY"}
    assert c.get("/api/shadow/pick/decisions/2024-02-29").status_code == 404


def test_the_next_step_never_offers_a_decision_whose_fill_has_passed(tmp_path):
    from qf.api.shadow import next_step
    from qf.live.ledger import Ledger
    from test_paper import Pick, market
    cal = market(tmp_path).calendar                               # sessions to 2024-02-05, a Monday
    led = Ledger("pick", root=tmp_path / "ledger")
    on_time = next_step("pick", Pick(), led, cal, now=pd.Timestamp("2024-02-05 18:00"))
    assert on_time["commands"] == ["python -m qf data update", "python -m qf shadow run pick"]
    assert "2024-02-29" in on_time["what"]                        # Feb 5 is no month end: the next one
    jan = market(tmp_path).replace(calendar=pd.DataFrame({"date": pd.bdate_range("2024-01-25", "2024-01-31")})).calendar
    assert next_step("pick", Pick(), led, jan, now=pd.Timestamp("2024-01-31 18:00"))["commands"] == \
        ["python -m qf shadow run pick"]                           # Jan 31 data on Jan 31 evening: in time
    late = next_step("pick", Pick(), led, jan, now=pd.Timestamp("2024-02-05"))
    assert late["commands"][0] == "python -m qf data update" and "晚了" in late["what"]


def test_the_pages_are_rebuilt_when_their_sources_are_newer(tmp_path):
    import os

    from qf.api import frontend
    web = tmp_path / "web"
    (web / "src").mkdir(parents=True)
    (web / "src" / "App.tsx").write_text("x")
    assert frontend.stale(web) == "web/dist/ 还没有构建"
    (web / "dist").mkdir()
    (web / "dist" / "index.html").write_text("built")
    os.utime(web / "src" / "App.tsx", (1_000, 1_000))
    assert frontend.stale(web) is None
    (web / "vite.config.ts").write_text("y")                      # newer than the build
    assert frontend.stale(web) == "vite.config.ts 比 web/dist/ 新"
