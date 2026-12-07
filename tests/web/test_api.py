"""Internal API: authentication, write operations, missing data directory, algorithm files, the single-page app, and assembly with create_app."""
import json

from fastapi.testclient import TestClient

from quantlab.api.app import create_app

# a write operation: once past authentication it is stopped by "the confirmed version number is wrong" (400), changing nothing
WRITE = "/api/data/reviews"
NOOP = {}


# -- authentication: the master token QUANTLAB_API_TOKEN --

def test_auth(world):
    c = world.client(api_token="secret")
    assert c.get("/api/overview").status_code == 401
    assert c.get("/api/overview", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.post(WRITE, json=NOOP).status_code == 401
    ok = {"Authorization": "Bearer secret"}
    assert c.get("/api/overview", headers=ok).status_code == 200
    assert c.post(WRITE, json=NOOP, headers=ok).status_code == 422                    # past authentication, stopped by validation of the request body
    assert c.get("/dashboard/").status_code == 200                                     # the page itself needs no token: fill it in after opening
    assert world.client().get("/api/overview").status_code == 200                     # no token configured locally: no check


# -- write operations --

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


def test_judge_a_quarantined_split(fresh):
    """A stock quarantined by the split check: the split queue lists it (from the quarantine list, #369); once judged it
    leaves the queue and can be found among the judged."""
    import pandas as pd

    from quantlab.data.store import Store
    store = Store(fresh.root)
    txn = store.begin("quarantine")
    txn.write("quarantine", pd.DataFrame({"sid": [5], "since": [pd.Timestamp("2024-12-31")], "day": [pd.Timestamp("2024-12-30")],
                                          "check_name": ["splits.consistent"], "detail": ["split 0.05 on 2024-12-30"]}))
    txn.commit()
    c = fresh.client()
    [s] = c.get("/api/data/suspects?kind=split").json()["suspects"]
    assert (s["sid"], s["date"], s["last_date"], s["days"]) == (5, "2024-12-30", "2024-12-30", 1)
    assert c.get("/api/data/window?kind=split&sid=5&day=2024-12-30").json()["series"]
    r = c.post("/api/data/reviews", json={"kind": "split", "sid": 5, "day": "2024-12-30", "verdict": "real"})
    assert r.status_code == 200 and r.json()["days"] == 1
    assert c.get("/api/data/suspects?kind=split").json()["suspects"] == []
    assert [x["kind"] for x in c.get("/api/data/reviews?kind=split").json()["reviews"]] == ["split"]


def test_quarantined_stocks_are_listed_and_judged(fresh):
    """A stock on the quarantine list (quantlab/data/quarantine.py): the review page lists it with its verdict, the overview counts it,
    and the console's data pages still show its prices so a human can look."""
    import pandas as pd

    from quantlab.data.store import Store
    c = fresh.client()
    assert c.get("/api/data/quarantine").json()["quarantined"] == [] and c.get("/api/overview").json()["data"]["quarantined"] == 0
    store = Store(fresh.root)
    split_day = store.read("splits", where="sid = 5")["date"].iloc[0]
    txn = store.begin("quarantine")
    through = pd.Timestamp(store.info("calendar")["max_date"])                  # put on the list by the last update
    txn.write("quarantine", pd.DataFrame({"sid": [5], "since": [through], "day": [split_day],
                                          "check_name": ["splits.consistent"], "detail": ["split 4 on the day: 9.00x"]}))
    txn.commit()
    [x] = c.get("/api/data/quarantine").json()["quarantined"]
    assert (x["sid"], x["day"], x["ratio"], x["sessions"], x["verdict"]) == (5, f"{split_day:%Y-%m-%d}", 4.0, 1, None) and x["symbol"]
    assert c.get("/api/overview").json()["data"]["quarantined"] == 1
    assert c.get(f"/api/data/window?kind=split&sid=5&day={split_day:%Y-%m-%d}").json()["series"]
    assert c.post("/api/data/reviews", json={"kind": "split", "sid": 5, "day": f"{split_day:%Y-%m-%d}", "verdict": "real"}).status_code == 200
    assert c.get("/api/data/quarantine").json()["quarantined"][0]["verdict"] == "real"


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
    assert r["manual_commands"] == [f"QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start daily --as-of {d}" for d in r["manual"]]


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
    for path in ("/", "/login", "/signup", "/forgot-password", "/reset-password", "/dashboard", "/dashboard/",
                 "/dashboard/strategy/long_12m", "/dashboard/data/review", "/docs", "/docs/tutorials/first-strategy"):
        r = c.get(path)
        assert r.status_code == 200 and "new UI" in r.text, path
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert c.get("/assets/missing.js").status_code == 404
    assert c.get("/no-such-page").status_code == 404                                  # outside the site's pages: not index.html
    r = c.get("/console/data/review?kind=cap", follow_redirects=False)                # the old address
    assert r.status_code == 301 and r.headers["location"] == "/dashboard/data/review?kind=cap"
    r = c.get("/api/no-such-thing")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
    assert c.get("/..%2F..%2Fpyproject.toml").status_code in (200, 404)
    assert "[project]" not in c.get("/..%2F..%2Fpyproject.toml").text


def test_spa_without_build(world, tmp_path):
    r = TestClient(world.app(static=tmp_path / "nothing")).get("/dashboard/models")
    assert r.status_code == 200 and "pnpm build" in r.text


# -- assembly with create_app --

def test_create_app_mounts_internal(world):
    c = TestClient(create_app(world.settings, world.connect))
    assert c.get("/api/overview").status_code == 200
    assert c.get("/v1/models").status_code == 404                               # /v1 is gone (the website reads the result files)


# -- a few points of the read endpoints --

def test_overview(world):
    """One request for the home page: what needs you, every strategy folder, the data's freshness, checks and issue queue."""
    o = world.client().get("/api/overview").json()
    assert o["as_of"] == str(world.last_day)
    s = {x["name"]: x for x in o["strategies"]}
    assert {"long_12m", "short_7d", "news_test"} <= set(s)                          # every folder, not only those with outputs
    assert s["long_12m"]["outputs"]["state"] == "written" and s["long_12m"]["outputs"]["at"]
    assert s["news_test"]["outputs"] == {"enabled": False, "state": "off", "at": None, "error_kind": None}
    assert s["news_test"]["backtests"] == 2 and s["news_test"]["latest_backtest"]["status"] == "failed"
    assert s["long_12m"]["config_error"] is None
    d = o["data"]
    assert d["updated_through"] and d["behind"] == 0 and d["version"]
    assert d["checks"] == {"day": d["updated_through"], "total": 2, "passed": 1, "warned": 1, "blocked": 0}
    assert d["coverage"] is None                                                     # the fake check's detail carries no counts
    assert d["issues"] == {"open": 1, "by_kind": {"new_security": 1}} and d["quarantined"] == 0
    kinds = [(n["level"], n["kind"], n["label"]) for n in o["needs_you"]]
    assert kinds == [("warn", "check", "To judge"), ("info", "issues", "Data issues")]
    assert o["needs_you"][0]["link"] == "/data/review?kind=cap" and "1 new security" in o["needs_you"][1]["text"]


def test_overview_reads_no_result_files_per_request(world, monkeypatch):
    """The index of each outputs strategy is kept in memory for a minute (it was a bucket download on every call)."""
    from quantlab.api.internal import results
    from quantlab.live import outputs
    results._indexes.clear()
    calls = []
    real = outputs.read_index
    monkeypatch.setattr(outputs, "read_index", lambda root, sid: calls.append(sid) or real(root, sid))
    c = world.client()
    for _ in range(3):
        assert c.get("/api/overview").status_code == 200
    assert sorted(calls) == ["long_12m", "short_7d"]


def test_overview_strategy_states(fresh):
    """Not written yet is waiting; a failed try of today's results step is failed and needs you; a failed data update says so."""
    from datetime import datetime, time

    from quantlab.api.internal import results
    from quantlab.core import NY, runs
    from quantlab.data import calendar as cal
    results._indexes.clear()
    d = cal.next_session(fresh.last_day)
    with fresh.connect() as conn:
        run_id, _ = runs.start(conn, "short_7d", d, "short_v1", "primary", code_version="test")
        runs.fail(conn, run_id, "model_error", "OutputError: no insights")
        run_id, _ = runs.start(conn, "data", d, "-", "primary", code_version="test")
        runs.fail(conn, run_id, "data_not_ready", "FMP has no close yet")
    o = fresh.client(now=lambda: datetime.combine(d, time(12), NY)).get("/api/overview").json()       # grading day d
    s = {x["name"]: x["outputs"] for x in o["strategies"]}
    assert s["long_12m"]["state"] == "waiting" and s["short_7d"] == {**s["short_7d"], "state": "failed", "error_kind": "model_error"}
    assert o["data"]["behind"] == 1 and o["data"]["update"]["error_kind"] == "data_not_ready"   # the data stops a day short
    first, second = o["needs_you"][:2]
    assert (first["kind"], first["label"]) == ("results", "Failed") and "short_7d" in first["text"]
    assert (second["kind"], second["label"], second["level"]) == ("data_update", "Waiting", "warn")


def test_overview_coverage_from_the_check():
    from quantlab.api.internal.overview import _coverage
    row = {"name": "prices.coverage", "detail": "2026-11-30: 5,140 securities with prices, 5,147 on the previous trading day (99.9%)"}
    assert _coverage([row], "2026-11-30") == {"day": "2026-11-30", "priced": 5140, "previous": 5147}
    assert _coverage([], "2026-11-30") is None


def test_runs_list_every_pipeline_run(world):
    got = world.client().get("/api/runs?limit=1000").json()
    assert {r["product"] for r in got["runs"]} == {"data", "features", "long_12m", "short_7d", "paper:paper_demo"}
    assert "v5" in got["models"] and "-" in got["models"]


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


def test_features_read_coverage_the_pipeline_saved(fresh):
    """The pipeline stores coverage in feature_coverage: the feature library page reads it directly without touching the data directory (a cold instance need not download a whole year of the features table)."""
    from quantlab.features import coverage
    with fresh.connect() as conn:
        assert coverage.precompute(conn, fresh.store) > 0
        assert coverage.precompute(conn, fresh.store) == 0                          # same result: skipped
    on, want = coverage.compute(fresh.store)
    got = TestClient(fresh.app(open_store=lambda: None)).get("/api/features").json()
    assert got["on"] == str(on) and got["features"]
    assert all(x["coverage"] == want.get(x["name"]) for x in got["features"])


def test_features_and_studies(world):
    c = world.client()
    f = {x["name"]: x for x in c.get("/api/features").json()["features"]}
    assert f["roic"]["coverage"] > 0 and f["roic"]["latest"]["summary"]["main"] is not None
    s = c.get("/api/studies").json()
    assert s["groups"][0]["name"] == "single_feature" and s["groups"][0]["trials"] == 1


def test_feature_studies_from_before_the_rename_still_count(fresh):
    """Studies run before 2026-12-01 are registered as single_factor with parameter factor: the newest run of a feature counts, whichever name it has."""
    c = fresh.client()
    before = c.get("/api/features").json()["features"]
    assert {x["name"]: x for x in before}["roic"]["latest"] is not None
    with fresh.connect() as conn:
        conn.execute("update experiments set name = 'single_factor', params = params - 'feature' || jsonb_build_object('factor', params->>'feature') "
                     "where name = 'single_feature'")
    got = {x["name"]: x for x in c.get("/api/features").json()["features"]}
    assert got["roic"]["latest"]["run_id"] == {x["name"]: x for x in before}["roic"]["latest"]["run_id"]


def test_old_coverage_table_name_still_takes_writes(connect):
    """047 renames factor_coverage to feature_coverage and leaves a view under the old name, so the release still running while the
    migration is run before it can read and upsert as before."""
    with connect() as conn:
        for v in (1, 2):
            conn.execute("insert into factor_coverage (date, grid, coverage) values ('2026-11-02', 'M', %s::jsonb) "
                         "on conflict (date, grid) do update set coverage = excluded.coverage, computed_at = now()", (f'{{"roic": {v}}}',))
        assert conn.execute("select coverage from feature_coverage").fetchall() == [{"coverage": {"roic": 2}}]


def test_security(world):
    from quantlab.testing import cases
    c = world.client()
    sec = c.get(f"/api/data/securities/C{cases.RESTATED:03d}").json()
    assert sec["prices"] and len(sec["prices"]) <= 250 and sec["statements"]
    old = c.get(f"/api/data/securities/{cases.OLD_SYMBOL}").json()               # an old ticker can also be found
    assert old["sid"] == cases.RENAMED
    assert c.get("/api/data/securities/NOPE").status_code == 404


def test_team_strategy_flags_and_curves(world):
    """Strategy backtests: those whose engine fingerprint equals this server's are standard, the others are flagged; fetching curves only gives a strategy's own backtests."""
    c = world.client()
    d = c.get("/api/team/strategies/news_test").json()
    by = {b["status"]: b for b in d["backtests"]}
    assert by["completed"]["engine_standard"] is True and by["completed"]["has_curve"] is True
    assert by["failed"]["engine_standard"] is False and by["failed"]["has_curve"] is False
    ok = by["completed"]["run_id"]
    assert [x["run_id"] for x in c.get(f"/api/team/strategies/news_test/curves?ids={ok}").json()["curves"]] == [ok]
    assert c.get(f"/api/team/strategies/grades_long/curves?ids={ok}").json()["curves"] == []      # other strategies' are not available
    assert c.get("/api/team/strategies/no_such").status_code == 404


def test_output_strategies_and_their_results(world):
    """Strategies with outputs are folders like any other (author from config.json); the result files are served as written."""
    import json

    from quantlab.live import outputs
    c = world.client()
    rows = {r["name"]: r for r in c.get("/api/team/strategies").json()["strategies"]}
    assert rows["news_test"]["outputs"] is False and rows["news_test"]["version"] is None and "latest_result" not in rows["news_test"]
    long = rows["long_12m"]
    assert long["outputs"] is True and long["version"] == "v5" and long["owner"] == "ligangyan" and long["config_error"] is None
    one = c.get("/api/team/strategies/long_12m").json()
    assert one["strategy"]["outputs"] and one["strategy"]["version"] == "v5"
    assert one["config"] == {"outputs": {"enabled": True, "schedule": "daily", "format": 1, "horizon": "12m"},
                             "paper_trade": {"enabled": True}, "live_trade": {"enabled": False}}
    index = c.get("/api/team/strategies/long_12m/results").json()
    assert index["latest"] == str(world.last_day) and index["version"] == "v5" and len(index["days"]) == 2
    day = c.get(f"/api/team/strategies/long_12m/results/{world.last_day}").json()
    want = json.loads((world.root / outputs.path("long_12m", world.last_day)).read_text())
    assert day == want and day["format"] == 1
    assert c.get("/api/team/strategies/long_12m/results/2001-01-02").status_code == 404
    assert c.get("/api/team/strategies/news_test/results").status_code == 404
    assert c.get("/api/team/strategies/Bad..name/results").status_code == 400


def test_paper_trade_tab(world):
    """paper_demo has one running account with two segments (quantlab/testing/seed.py seed_paper); its day files are served as written."""
    c = world.client()
    got = c.get("/api/team/strategies/paper_demo/paper").json()
    assert got["enabled"] is True and got["account"] == "a1" and [s["n"] for s in got["accounts"][0]["segments"]] == [1, 2]
    assert got["days"][0]["day"] == "2024-10-31" and got["latest"]["day"] == got["days"][-1]["day"] == "2024-12-31"
    assert got["totals"]["trading_days"] == len(got["days"]) - 1 and got["short_history"] is True
    assert got["statistics"]["Sharpe Ratio"] and set(got["charts"]["Equity"]) == {"Strategy", "Benchmark"}
    assert set(got["charts"]["Drawdown"]) == {"Strategy"} and got["statistics"]["Turnover (Annual)"] != "—"
    assert [n["status"] for n in got["nights"]] == ["succeeded"] and got["next_open"] == "2025-01-02"
    assert c.get("/api/team/strategies/paper_demo/paper?account=a1").json()["account"] == "a1"
    assert c.get("/api/team/strategies/paper_demo/paper?account=a9").status_code == 404
    assert c.get("/api/team/strategies/paper_demo/paper?account=../x").status_code == 400
    day = c.get("/api/team/strategies/paper_demo/paper/a1/2024-12-02").json()
    assert day["segment"] == 2 and day["day"] == "2024-12-02"
    assert c.get("/api/team/strategies/paper_demo/paper/a1/2001-01-02").status_code == 404
    # Orders and Log: the backtest shapes, newest fills first, read day file by day file
    every = c.get("/api/team/strategies/paper_demo/paper/a1/orders?limit=5000").json()
    assert every["total"] == got["totals"]["fills"] == len(every["orders"]) and every["orders"][0]["day"] == "2024-12-31"
    assert [o["day"] for o in every["orders"]] == sorted((o["day"] for o in every["orders"]), reverse=True)
    page = c.get("/api/team/strategies/paper_demo/paper/a1/orders?limit=3&offset=2").json()
    assert page["total"] == every["total"] and page["orders"] == every["orders"][2:5]
    assert c.get("/api/team/strategies/paper_demo/paper/a1/orders?symbol=spy").json()["total"] == every["total"]
    assert c.get("/api/team/strategies/paper_demo/paper/a1/orders?symbol=ZZZ").json() == {"total": 0, "orders": []}
    log = c.get("/api/team/strategies/paper_demo/paper/a1/log?tail=4").json()
    assert len(log["lines"]) == 4 and log["total"] == sum(r["log"] for r in got["days"]) > 4
    assert log["lines"] == c.get("/api/team/strategies/paper_demo/paper/a1/log?tail=200000").json()["lines"][-4:]
    assert c.get("/api/team/strategies/paper_demo/paper/a9/orders").status_code == 404
    none = c.get("/api/team/strategies/news_test/paper").json()                 # paper never on: nothing yet
    assert (none["enabled"], none["accounts"], none["account"], none["latest"]) == (False, [], None, None)


def test_strategies_come_from_folders(fresh):
    """The list is this site's strategies/ folders (2026-11-29): backtests of a strategy the site has no folder for stay hidden until it has one;
    code_same compares a backtest's code fingerprint with the site's folder."""
    from quantlab.engine import registry
    from quantlab.research import experiments
    with fresh.connect() as conn:
        for run_id, name, code in (("20261129T100000-ghost0", "ghost", "x"), ("20261129T100001-news02", "news_test", "2-0ld0ld0ld0ld"),
                                   ("20261129T100002-news03", "news_test", registry.code_fingerprint(fresh.strategies / "news_test")),
                                   ("20261129T100003-news04", "news_test", "0ld0ld0ld0ld")):     # the format before 2026-12-03
            experiments.record_start(conn, {"run_id": run_id, "kind": "backtest", "name": name, "code_version": "abc1234", "where": "local",
                                            "status": "running", "requested_by": "a@example.com"})
            experiments.record_finish(conn, run_id, "completed", {"statistics": {}, "code": code})
    c = fresh.client()
    rows = {r["name"]: r for r in c.get("/api/team/strategies").json()["strategies"]}
    assert "ghost" not in rows and rows["news_test"]["backtests"] == 5 and rows["news_test"]["owner"] == "Member A"
    assert c.get("/api/team/strategies/ghost").status_code == 404
    same = {b["run_id"]: b["code_same"] for b in c.get("/api/team/strategies/news_test").json()["backtests"]}
    assert same["20261129T100001-news02"] is False and same["20261129T100002-news03"] is True and same["20250201T120000-news00"] is None
    assert same["20261129T100003-news04"] is None                              # an old fingerprint can't be compared: not flagged
    (fresh.strategies / "ghost").mkdir()                                       # the folder arrives (merged): its backtest shows
    (fresh.strategies / "ghost" / "main.py").write_text("# ghost\n")
    assert c.get("/api/team/strategies/ghost").json()["backtests"][0]["run_id"] == "20261129T100000-ghost0"


def test_strategy_code_and_orders(fresh):
    c = fresh.client()
    code = c.get("/api/team/strategies/news_test").json()["code"]
    assert code["files"] == ["config.json", "main.py"]
    run = "20261128T140000-0000cc"
    d = fresh.root / "runs" / run
    d.mkdir(parents=True)
    (d / "trades.csv").write_text("day,order_id,symbol,sid,quantity,price,fee,tag\n"
                                  "2024-01-02,1,AAA,1,10,5.5,0.1,rebalance\n2024-02-01,2,AAA,1,-10,6.0,0.1,\n")
    got = c.get(f"/api/backtests/{run}/orders?limit=1").json()
    assert got["total"] == 2 and got["orders"] == [{"day": "2024-02-01", "symbol": "AAA", "quantity": -10.0, "price": 6.0,
                                                    "fee": 0.1, "tag": ""}]
    assert c.get(f"/api/backtests/{run}/orders?symbol=aaa").json()["total"] == 2
    assert c.get(f"/api/backtests/{run}/orders?symbol=BBB").json()["total"] == 0
    assert c.get("/api/backtests/20261128T140000-0000cd/orders").json() == {"total": 0, "orders": []}
    assert c.get(f"/api/backtests/{run}/positions").json()["day"] is None        # a run without positions.json
    held = {"day": "2024-02-01", "cash": 100.0, "equity": 155.0, "positions": [{"symbol": "AAA", "sid": 1, "quantity": 10.0,
            "avg_price": 5.5, "price": 5.5, "value": 55.0, "weight": 0.35, "since": "2024-01-02"}]}
    (d / "positions.json").write_text(json.dumps(held))
    assert c.get(f"/api/backtests/{run}/positions").json() == held


def test_code_reads_parameters_and_start(world):
    from quantlab.api.internal.providers import real_providers
    from quantlab.api.internal.team import _code
    got = _code(real_providers(world.settings, world.connect), "momentum_top20", "main@test")
    assert got["parameters"] == {"top": "20"} and got["start"] == "2010-01-01" and got["files"] == ["config.json", "main.py"]
    assert got["cash"] == 1_000_000 and got["cash_set"] and got["benchmark"] == "SPY"
    assert _code(real_providers(world.settings, world.connect), "long_12m", "main@test")["parameters"]["version"]
