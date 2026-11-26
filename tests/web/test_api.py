"""Internal API: authentication, write operations, missing data directory, algorithm files, the single-page app, and assembly with create_app."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app

# a write operation: once past authentication it is stopped by "the confirmed version number is wrong" (400), changing nothing
WRITE = "/api/data/reviews"
NOOP = {}


# -- authentication: the same token as /v1 --

def test_auth(world):
    c = world.client(api_token="secret")
    assert c.get("/api/overview").status_code == 401
    assert c.get("/api/overview", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.post(WRITE, json=NOOP).status_code == 401
    ok = {"Authorization": "Bearer secret"}
    assert c.get("/api/overview", headers=ok).status_code == 200
    assert c.post(WRITE, json=NOOP, headers=ok).status_code == 422                    # past authentication, stopped by validation of the request body
    assert c.get("/console/").status_code == 200                                       # the page itself needs no token: fill it in after opening
    assert world.client().get("/api/overview").status_code == 200                     # no token configured locally: no check


# -- write operations --

def test_console_cannot_release(fresh):
    """The console is view-only: switching a version is done only locally with ql versions release (a year of history must be backfilled first)."""
    body = {"effective_from": str(fresh.last_day + timedelta(days=1)), "confirm": "v5"}
    assert fresh.client().post("/api/models/v5/release", json=body).status_code in (404, 405)


def test_grades_page_defaults_to_a_model_that_has_grades(fresh):
    """A version was just switched and has not published a single day: the grades page defaults to the latest version that has published, not an empty page (hit online on 2026-11-22)."""
    from quantlab.sweetvaluelab import admin
    c = fresh.client()
    assert c.get("/api/grades/days").json()["model"] == "v4"                       # normally: the current version
    with fresh.connect() as conn:
        admin.add_model(conn, "v9", "grades", 2, "us_top3000_adv1m", "test: never published", "long_v5")
        admin.release(conn, "v9", fresh.last_day + timedelta(days=1), "test")
    d = c.get("/api/grades/days").json()
    assert d["model"] in ("v4", "v5") and d["days"] and "v9" in d["models"]
    assert c.get("/api/grades/days?model=v9").json()["days"] == []                 # explicitly chosen: honestly empty
    cmp = c.get(f"/api/grades/compare?a={d['model']}").json()
    assert cmp["b"] in ("v4", "v5") and cmp["b"] != d["model"] and cmp["series"]     # not compared with v9, which has no data


def test_review_removes_suspect(fresh, monkeypatch):
    from quantlab.data import quality as q
    monkeypatch.setattr(q, "REVIEW_DAYS", 10_000)         # the fake data's suspicious market cap is in 2022, which the default one year cannot see
    c = fresh.client()
    before = c.get("/api/data/suspects?kind=cap").json()["suspects"]
    assert before, "the fake data should have a suspicious market cap (the 1-for-4 one)"
    s = before[0]
    r = c.post("/api/data/reviews", json={"kind": "cap", "sid": s["sid"], "day": s["date"], "last_day": s["last_date"],
                                          "verdict": "wrong", "note": "split did not match"})
    assert r.status_code == 200 and r.json()["days"] == s["days"]
    after = c.get("/api/data/suspects?kind=cap").json()["suspects"]
    assert (s["sid"], s["date"]) not in {(x["sid"], x["date"]) for x in after}
    reviews = c.get("/api/data/reviews?kind=cap").json()["reviews"]
    assert {r["verdict"] for r in reviews} == {"wrong"} and reviews[0]["note"] == "split did not match"
    assert reviews[0]["symbol"] == s["symbol"]


def test_judge_a_stuck_split(fresh):
    """Split check stuck: the review page's split queue lists it; once judged it leaves the queue and can be found among the judged."""
    from quantlab.data import quality as q
    item = {"kind": "split", "sid": 5, "symbol": "SOS", "day": "2024-12-30", "ratio": 0.05, "close": 0.15,
            "prev_close": 0.16, "move": 0.047}
    with fresh.connect() as conn:
        q.record_checks(conn, fresh.last_day, [q.CheckResult("splits.consistent", "block", False, "stuck", (item,))])
    c = fresh.client()
    [s] = c.get("/api/data/suspects?kind=split").json()["suspects"]
    assert (s["sid"], s["date"], s["last_date"], s["days"]) == (5, "2024-12-30", "2024-12-30", 1)
    assert c.get("/api/data/window?kind=split&sid=5&day=2024-12-30").json()["series"]
    r = c.post("/api/data/reviews", json={"kind": "split", "sid": 5, "day": "2024-12-30", "verdict": "real"})
    assert r.status_code == 200 and r.json()["days"] == 1
    assert c.get("/api/data/suspects?kind=split").json()["suspects"] == []
    assert [x["kind"] for x in c.get("/api/data/reviews?kind=split").json()["reviews"]] == ["split"]


def test_blocked_card(fresh):
    """Data update stuck: the endpoint says which check, which security and how to release it; null when not stuck."""
    from quantlab.data import quality as q
    c = fresh.client()
    assert c.get("/api/data/blocked").json() == {"blocked": None}
    item = {"kind": "split", "sid": 5, "symbol": "SOS", "day": "2024-12-30", "ratio": 0.05, "close": 0.15,
            "prev_close": 0.16, "move": 0.047}
    with fresh.connect() as conn:
        q.record_checks(conn, fresh.last_day, [q.CheckResult("splits.consistent", "block", False, "stuck", (item,))])
    b = c.get("/api/data/blocked").json()["blocked"]
    assert b["attempts"] == 1 and b["pending"] == 1
    [check] = b["checks"]
    assert check["fix"] == "review" and check["items"][0]["symbol"] == "SOS" and check["items"][0]["verdict"] is None


def test_blocked_card_says_when_it_takes_effect(fresh):
    """Looking after being stuck for two trading days: which day the next scheduled run rates, the earlier unpublished rating days need a manual rerun, from latest to earliest."""
    from datetime import datetime, time

    from quantlab.core import NY
    from quantlab.data import calendar as cal
    from quantlab.data import quality as q
    d1 = cal.next_session(fresh.last_day)                     # the fake data was last published on last_day
    d2 = cal.next_session(d1)
    with fresh.connect() as conn:
        q.record_checks(conn, d1, [q.CheckResult("prices.coverage", "block", False, "half missing")])
    c = fresh.client(now=lambda: datetime.combine(d2, time(12), NY))
    r = c.get("/api/data/blocked").json()["blocked"]["release"]
    assert r["missed"] == [str(d2), str(d1)] and r["manual"] == [str(d2), str(d1)]   # noon: the schedule rates the next trading day
    assert r["next_run"].startswith(str(d2)) and r["next_as_of"] == str(cal.next_session(d2))
    assert "actions/workflows/daily.yml" in r["actions_url"]


def test_suspects_scan_only_recent_days_once_per_version(fresh, monkeypatch):
    """The review page does not scan the whole history by default (on 2026-11-25 scanning all history blew up the online instance); one data version is computed only once,
    and several simultaneous requests also compute once, with verdicts filtered outside the cache."""
    import threading
    import time as clock
    from datetime import date, timedelta

    from quantlab.data import quality as q
    calls = []
    real = q.flags

    def slow(store, kind, *, first=None, last=None):
        calls.append((kind, first))
        clock.sleep(0.3)
        return real(store, kind, first=first, last=last)

    monkeypatch.setattr(q, "flags", slow)
    c = fresh.client()
    through = date.fromisoformat(fresh.store.info("calendar")["max_date"])
    since = str(through - timedelta(days=q.REVIEW_DAYS))
    got = []
    threads = [threading.Thread(target=lambda: got.append(c.get("/api/data/suspects?kind=cap").json())) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [g["since"] for g in got] == [since] * 4
    assert calls == [("cap", through - timedelta(days=q.REVIEW_DAYS))]        # not None (whole history), and computed only once
    c.get("/api/data/suspects?kind=price")
    c.get("/api/data/suspects?kind=cap")
    assert [k for k, _ in calls] == ["cap", "price"]                                  # each kind computed once, cached


def test_suspects_read_what_the_pipeline_precomputed(fresh, monkeypatch):
    """The pipeline precomputes suspicious values into data_flags: the review page reads them directly instead of computing on a cold instance; only when the data changes (fingerprint mismatch) is it computed once and stored back."""
    from quantlab.data import quality as q
    monkeypatch.setattr(q, "REVIEW_DAYS", 10_000)
    with fresh.connect() as conn:
        assert q.precompute_flags(conn, fresh.store) == {"cap": len(q.flags(fresh.store, "cap", first=q.review_since(fresh.store))),
                                                         "price": len(q.flags(fresh.store, "price", first=q.review_since(fresh.store)))}
        assert q.precompute_flags(conn, fresh.store) == {}                     # same data: skipped
    want = q.suspects(fresh.store, "cap", q.MemoryReviews(), first=q.review_since(fresh.store))
    calls, real = [], q.flags
    monkeypatch.setattr(q, "flags", lambda store, kind, **kw: calls.append(kind) or real(store, kind, **kw))
    got = fresh.client().get("/api/data/suspects?kind=cap").json()["suspects"]
    assert got and calls == []                                                 # reads the stored ones, nothing computed on the spot
    assert [(s["sid"], s["date"][:10]) for s in got] == [(int(r.sid), str(r.date.date())) for r in want.itertuples()]

    with fresh.connect() as conn:                                              # what is stored is for other data: treat as never computed
        conn.execute("update data_flags set data_key = 'old'")
    fresh.client().get("/api/data/suspects?kind=cap")
    assert calls == ["cap"]
    with fresh.connect() as conn:
        assert conn.execute("select data_key from data_flags where kind = 'cap'").fetchone()["data_key"] == q.flags_key(fresh.store)


def test_issue_status(fresh):
    c = fresh.client()
    issue = c.get("/api/data/issues").json()["issues"][0]
    assert c.post(f"/api/data/issues/{issue['id']}", json={"status": "ignored", "note": "fake"}).status_code == 200
    assert c.get("/api/data/issues").json()["issues"] == []
    done = c.get("/api/data/issues?status=all").json()["issues"][0]
    assert done["status"] == "ignored" and done["resolved_by"] == "console" and done["detail"]["note"] == "fake"
    assert c.post("/api/data/issues/9999", json={"status": "resolved"}).status_code == 404


# -- data directory missing --

def test_no_data_root(fresh, tmp_path):
    c = TestClient(fresh.app(open_store=lambda: None))
    r = c.get("/api/data/tables")
    assert r.status_code == 503 and "data directory" in r.json()["detail"]
    assert c.get("/api/overview").json()["data"]["version"] is None


# -- strategy files --

def test_strategy_files(world):
    c = world.client()
    names = {s["name"] for s in c.get("/api/strategies").json()["strategies"]}
    assert {"long_12m", "short_7d"} <= names
    ok = c.get("/api/strategies/long_12m/files/main.py")
    assert ok.status_code == 200 and "class Long12m" in ok.text
    for bad in ("/api/strategies/long_12m/files/..%2F..%2Fpyproject.toml",
                "/api/strategies/long_12m/files/..%2Fruff.toml",
                "/api/strategies/..%2Fquantlab/files/cli.py",
                "/api/strategies/long_12m/files/%2Fetc%2Fpasswd"):
        assert c.get(bad).status_code in (400, 404), bad
    assert c.get("/api/strategies/long_12m/files/../../pyproject.toml").status_code in (400, 404)
    assert c.get("/api/strategies/long_12m/files/nope.py").status_code == 404
    assert c.get("/api/strategies/long_12m/files/README.md").status_code == 400


def test_run_ids_are_checked(world):
    c = world.client()
    assert c.get("/api/backtests/..%2F..%2Fetc/log").status_code in (400, 404)
    assert c.get("/api/backtests/nope").status_code == 404
    assert c.get("/api/runs/not-a-uuid").status_code == 400


# -- single-page app --

def test_spa(world, tmp_path):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>new UI</html>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    c = TestClient(world.app(static=static))
    for path in ("/console", "/console/", "/console/grades/2025-01-02/v4", "/console/data/review"):
        r = c.get(path)
        assert r.status_code == 200 and "new UI" in r.text, path
    assert c.get("/console/assets/app.js").text == "console.log(1)"
    assert c.get("/console/assets/missing.js").status_code == 404
    r = c.get("/api/no-such-thing")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
    assert c.get("/console/..%2F..%2Fpyproject.toml").status_code in (200, 404)
    assert "[project]" not in c.get("/console/..%2F..%2Fpyproject.toml").text


def test_spa_without_build(world, tmp_path):
    r = TestClient(world.app(static=tmp_path / "nothing")).get("/console/models")
    assert r.status_code == 200 and "pnpm build" in r.text


# -- assembly with create_app --

def test_create_app_mounts_internal(world):
    c = TestClient(create_app(world.settings, world.connect, migrate=False))
    assert c.get("/api/overview").status_code == 200
    assert c.get("/v1/models").status_code == 200


# -- a few points of the read endpoints --

def test_overview(world):
    o = world.client().get("/api/overview").json()
    grades = next(p for p in o["products"] if p["product"] == "grades")
    assert grades["primary"] == "v4" and grades["state"] == "published" and grades["published_at"]
    assert o["data"]["checks"]["warn_failed"] == 1 and o["data"]["checks"]["block_failed"] == 0
    assert {c["product"] for c in o["board"]} >= {"grades", "data"}
    assert any(a["kind"] == "issues" for a in o["alerts"])


def test_grades_day_filters(world):
    c = world.client()
    rows = c.get(f"/api/grades/{world.last_day}/v4").json()["rows"]
    s = c.get(f"/api/grades/{world.last_day}/v4?grade=S").json()["rows"]
    assert s and {r["grade"] for r in s} == {"S"} and len(s) < len(rows)
    t = rows[0]["ticker"]
    assert {r["ticker"] for r in c.get(f"/api/grades/{world.last_day}/v4?q={t.lower()}").json()["rows"]} == {t}
    assert c.get(f"/api/grades/{world.last_day}/v4?grade=X").status_code == 400
    assert c.get("/api/grades/2001-01-02/v4").status_code == 404


def test_grades_day_has_company_sector_and_cap(world):
    rows = world.client().get(f"/api/grades/{world.last_day}/v4").json()["rows"]
    named = [r for r in rows if r["name"]]
    assert len(named) == len(rows)                                  # every one in the fake data has a name
    assert all(r["market_cap"] and r["market_cap"] > 0 for r in rows)
    assert {"name", "sector", "market_cap"} <= set(rows[0])


def test_grades_day_without_data_root_still_works(fresh):
    c = TestClient(fresh.app(open_store=lambda: None))
    rows = c.get(f"/api/grades/{fresh.last_day}/v4").json()["rows"]
    assert rows and rows[0]["name"] is None and rows[0]["market_cap"] is None


def test_grades_day_reads_company_info_the_pipeline_saved(fresh):
    """The pipeline stores company info in company_snapshots: the rating-day page reads it directly without touching the data directory (a cold instance need not download the market-cap table)."""
    from quantlab.sweetvaluelab import companies
    with fresh.connect() as conn:
        assert companies.precompute(conn, fresh.store, fresh.last_day) > 0
        assert companies.precompute(conn, fresh.store, fresh.last_day) == 0          # already stored: skipped
    c = TestClient(fresh.app(open_store=lambda: None))
    rows = c.get(f"/api/grades/{fresh.last_day}/v4").json()["rows"]
    want = companies.compute(fresh.store, fresh.last_day)
    assert rows and all(r["name"] == want[r["ticker"]]["name"] for r in rows)
    assert any(r["market_cap"] for r in rows)


def test_compare_and_ticker(world):
    c = world.client()
    cmp = c.get("/api/grades/compare?a=v4&b=v5").json()
    assert cmp["series"] and cmp["date"] == str(world.last_day) and sum(x["n"] for x in cmp["crosstab"]) > 0
    # same basis as ql grades compare (compare.compare)
    from quantlab.sweetvaluelab import compare as m4
    with world.connect() as conn:
        want = m4.compare(conn, (world.last_day, "v4"), (world.last_day, "v5"))
    got = cmp["summary"]
    assert got["overlap"] == want["universe"]["overlap"] and got["same_grade"] == want["same_grade"]
    assert got["within_one"] == want["within_one"] and got["rank_corr"] == want["rank_corr"]
    ticker = c.get(f"/api/grades/{world.last_day}/v4?grade=S").json()["rows"][0]["ticker"]
    t = c.get(f"/api/tickers/{ticker.lower()}").json()
    assert t["ticker"] == ticker and set(t["models"]) == {"v4", "v5"}
    assert t["company"]["name"] and t["company"]["market_cap"] > 0


def test_backtest_detail_files(world):
    c = world.client()
    bt = "20250101T120000-000000"
    d = c.get(f"/api/backtests/{bt}").json()
    assert d["summary"]["main"] is not None and d["has_evaluation"] and d["insight_days"]
    day = c.get(f"/api/backtests/{bt}/insights/{d['insight_days'][-1]}").json()
    assert day["as_of"] == d["insight_days"][-1] and day["insights"]
    assert c.get(f"/api/backtests/{bt}/insights/2001-01-02").status_code == 404
    log = c.get(f"/api/backtests/{bt}/log?tail=2").json()
    assert len(log["lines"]) == 2 and log["total"] > 2
    failed = c.get("/api/backtests/20250103T120000-000002").json()
    assert failed["summary"] is None and failed["experiment"]["status"] == "failed"
    assert c.get("/api/backtests/20250103T120000-000002/evaluation").status_code == 404
    listed = c.get("/api/backtests").json()["backtests"]
    assert all(x["start"] for x in listed)


def test_factors_read_coverage_the_pipeline_saved(fresh):
    """The pipeline stores coverage in factor_coverage: the factor library page reads it directly without touching the data directory (a cold instance need not download a whole year of the feature table)."""
    from quantlab.factors import coverage
    with fresh.connect() as conn:
        assert coverage.precompute(conn, fresh.store) > 0
        assert coverage.precompute(conn, fresh.store) == 0                          # same result: skipped
    on, want = coverage.compute(fresh.store)
    got = TestClient(fresh.app(open_store=lambda: None)).get("/api/factors").json()
    assert got["on"] == str(on) and got["factors"]
    assert all(x["coverage"] == want.get(x["name"]) for x in got["factors"])


def test_factors_and_studies(world):
    c = world.client()
    f = {x["name"]: x for x in c.get("/api/factors").json()["factors"]}
    assert f["roic"]["coverage"] > 0 and f["roic"]["latest"]["summary"]["main"] is not None
    s = c.get("/api/studies").json()
    assert s["groups"][0]["name"] == "single_factor" and s["groups"][0]["trials"] == 1


def test_security(world):
    from quantlab.testing import cases
    c = world.client()
    sec = c.get(f"/api/data/securities/C{cases.RESTATED:03d}").json()
    assert sec["prices"] and len(sec["prices"]) <= 250 and sec["statements"]
    old = c.get(f"/api/data/securities/{cases.OLD_SYMBOL}").json()               # an old ticker can also be found
    assert old["sid"] == cases.RENAMED
    assert c.get("/api/data/securities/NOPE").status_code == 404


def test_compare_default_other_prefers_current_then_previous():
    """The compare page with no B given: if A is not the current version compare with the current version; if A is the current version compare with the one just replaced; then by version from newest to oldest."""
    from datetime import date as d

    from quantlab.sweetvaluelab.console.grades import _default_other

    class G:
        def __init__(self, current, ended):
            self.current, self.ended = current, ended        # the current version; replaced ones [(version, last day)]

        def open_assignment(self, conn, product, role=None, model_version=None):
            return {"model_version": self.current} if self.current else None

        def assignments(self, conn):
            return [{"product": "grades", "role": "primary", "model_version": m, "effective_to": t} for m, t in self.ended]

        def published_days(self, conn, model, limit):   # in this fake every version published the same day
            return ["2026-11-20"]

    models = ["v1", "v2", "v4", "v5"]
    g = G("v5", [("v1", d(2026, 11, 2)), ("v2", d(2026, 11, 23))])
    assert _default_other(None, g, "grades", models, "v5") == "v2"           # the one just replaced
    assert _default_other(None, g, "grades", models, "v1") == "v5"           # a historical version is compared with the current one
    assert _default_other(None, G("v5", []), "grades", models, "v5") == "v4"  # never switched: versions from newest to oldest


def test_compare_series_cached_matches_store(world):
    """Agreement is cached per day in the app: the first call, the second call and the result with from/to all equal a direct query of the store."""
    from quantlab.sweetvaluelab import store as m4
    c = world.client()
    with world.connect() as conn:
        want = [{**r, "as_of": str(r["as_of"])} for r in m4.agreement(conn, "v4", "v5")]
    assert want
    for _ in range(2):
        got = c.get("/api/grades/compare?a=v4&b=v5").json()["series"]
        assert got == want
    first = want[1]["as_of"]
    got = c.get(f"/api/grades/compare?a=v4&b=v5&from={first}").json()["series"]
    assert got == [r for r in want if r["as_of"] >= first]


def test_products_registry_and_studies_by_product(world):
    """The strategy registry serves as the console navigation; studies are assigned to a strategy by registered name."""
    from quantlab.sweetvaluelab import products as registry
    c = world.client()
    ps = {p["key"]: p for p in c.get("/api/products").json()["products"]}
    assert list(ps) == ["grades", "grades_short"] and ps["grades"]["needs_primary"] and ps["grades_short"]["needs_primary"]
    assert ps["grades"]["v1_prefix"] == "/v1" and ps["grades_short"]["v1_prefix"] == "/v1/short"
    assert registry.of_study("short_ml_signal") == "grades_short" and registry.of_study("single_factor") == "grades"
    assert registry.of_study("something_else") is None
    everything = c.get("/api/studies").json()
    assert everything["studies"] and all("product" in s for s in everything["studies"])
    long = c.get("/api/studies?product=grades").json()
    assert long["studies"] and {s["product"] for s in long["studies"]} == {"grades"}
    assert {g["product"] for g in long["groups"]} == {"grades"}
    assert c.get("/api/studies?product=grades_short").json() == {"studies": [], "groups": []}
    none = c.get("/api/studies?product=-").json()                                  # not assigned to any strategy
    assert {x["product"] for x in none["studies"]} <= {None}


def test_registry_drives_the_rules():
    from quantlab.sweetvaluelab import PRODUCTS
    from quantlab.sweetvaluelab import products as registry
    from quantlab.sweetvaluelab.daily import MAX_DAILY_CHANGED_BY_PRODUCT
    from quantlab.sweetvaluelab.watchdog import PRODUCTS_WITH_PRIMARY
    assert PRODUCTS == ("grades", "grades_short") == registry.keys()
    assert PRODUCTS_WITH_PRIMARY == ("grades", "grades_short")             # short-term went public on 2026-11-25 and must also publish on time
    assert MAX_DAILY_CHANGED_BY_PRODUCT == {"grades": 0.4, "grades_short": 0.6}
    with pytest.raises(KeyError, match="No strategy"):
        registry.get("nope")


def test_backtests_filtered_by_product(world):
    c = world.client()
    long = c.get("/api/backtests?product=grades").json()
    assert {b["name"] for b in long["backtests"]} <= {"long_12m"}
    assert c.get("/api/backtests?product=grades_short").json()["backtests"] == []


def test_scores_pick_a_horizon_with_enough_days(fresh):
    """Version scores (v5; in the shared fake world v4 already has a few rows): when the 12-month answers are not revealed yet, 1 month is the default view; the key numbers come from research.live.summary."""
    import json
    from datetime import date as d
    from datetime import timedelta as td
    with fresh.connect() as conn:
        for i in range(30):
            for h, ic in ((21, 0.05), (63, 0.02)):
                if h == 63 and i >= 5:
                    continue
                conn.execute("insert into version_scores (product, model_version, as_of, horizon, live, in_sample, n, "
                             "rank_ic, grade_ret, beat, spy_ret) values ('grades', 'v5', %s, %s, %s, false, 100, %s, "
                             "%s::jsonb, %s::jsonb, 0.01)",
                             (d(2024, 1, 1) + td(days=i), h, i >= 25, ic,
                              json.dumps({"S": 0.03, "D": -0.01, "all": 0.01}), json.dumps({"S": 0.6, "all": 0.5})))
    c = fresh.client()
    brief = c.get("/api/scores?product=grades").json()
    assert brief["main_metric"] == "beat" and brief["by_version"]["v5"]["horizon"] == 21
    assert brief["by_version"]["v5"]["days"] == 30 and brief["by_version"]["v5"]["ic_mean"] == pytest.approx(0.05)
    s = c.get("/api/scores/v5").json()
    assert s["horizon"] == 21 and [h["horizon"] for h in s["horizons"]] == [252, 21, 63]
    assert {h["horizon"]: (h["days"], h["live_days"]) for h in s["horizons"]} == {252: (0, 0), 21: (30, 5), 63: (5, 0)}
    assert s["beat"] == pytest.approx(0.1) and s["spread"] == pytest.approx(0.04) and len(s["points"]) == 30
    assert c.get("/api/scores/v5?horizon=63&segment=history").json()["days"] == 5
    assert c.get("/api/scores/v5?segment=live").json()["days"] == 5
    assert c.get("/api/scores/v5?horizon=5").status_code == 400
    assert c.get("/api/scores/nope").status_code == 404
    assert c.get("/api/scores?product=nope").status_code == 404



def test_team_strategy_flags_and_curves(world):
    """Registered strategies: those whose engine fingerprint equals this server's are standard, the others are flagged; fetching curves only gives a strategy's own backtests."""
    c = world.client()
    d = c.get("/api/team/strategies/news_test").json()
    by = {b["status"]: b for b in d["backtests"]}
    assert by["completed"]["engine_standard"] is True and by["completed"]["has_curve"] is True
    assert by["failed"]["engine_standard"] is False and by["failed"]["has_curve"] is False
    ok = by["completed"]["run_id"]
    assert [x["run_id"] for x in c.get(f"/api/team/strategies/news_test/curves?ids={ok}").json()["curves"]] == [ok]
    assert c.get(f"/api/team/strategies/grades_long/curves?ids={ok}").json()["curves"] == []      # other strategies' are not available
    assert c.get("/api/team/strategies/no_such").status_code == 404
