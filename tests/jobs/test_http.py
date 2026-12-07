"""The endpoints on the service that trigger jobs (quantlab/jobs/http.py): this is what Cloud Scheduler calls."""
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from quantlab.api.auth import require_token
from quantlab.core.settings import Settings
from quantlab.jobs import http


def _client(deps, token="t0ken"):
    settings = Settings(data_root=deps.settings.data_root, api_token=token, code_version="test")
    app = FastAPI()
    app.include_router(http.build(settings, deps_factory=lambda: deps), dependencies=[Depends(require_token(settings))])
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_needs_the_token(deps):
    client, _ = _client(deps)
    assert client.post("/tasks/daily").status_code == 401
    assert client.post("/tasks/watchdog", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_daily_runs_the_pipeline(deps, world):
    client, auth = _client(deps)
    body = client.post("/tasks/daily", headers=auth).json()
    assert body["state"] == "done" and body["as_of"] == "2026-11-20" and body["alerts"] == []
    assert [s["name"] for s in body["steps"]] == ["data", "features", "results:long_12m", "results:short_7d"]
    # the old workflow still sends product=, test=, force=: ignored
    again = client.post("/tasks/daily", params={"as_of": "2026-11-20", "product": "grades,grades_short", "test": False},
                        headers=auth).json()
    assert again["state"] == "done" and [s["state"] for s in again["steps"]] == ["skipped"] * 4


def test_daily_returns_the_alerts_it_fired(deps, world):
    from quantlab.core.errors import DataCheckFailed
    bad = type("C", (), {"name": "prices.coverage", "level": "block", "ok": False, "detail": "half missing"})()
    world.update_error = DataCheckFailed([bad])
    client, auth = _client(deps)
    body = client.post("/tasks/daily", headers=auth).json()
    assert body["state"] == "failed" and [a["alert"] for a in body["alerts"]] == ["data_check_failed"]


def test_daily_bad_day_is_400(deps):
    client, auth = _client(deps)
    r = client.post("/tasks/daily", params={"as_of": date(2026, 11, 26).isoformat()}, headers=auth)
    assert r.status_code == 400 and "not a trading day" in r.json()["detail"]


def test_watchdog_reports_problems(deps, world):
    world.written.add(("short_7d", date(2026, 11, 20)))                     # only long_12m is missing
    client, auth = _client(deps)
    body = client.post("/tasks/watchdog", headers=auth).json()
    assert len(body["problems"]) == 1 and body["problems"][0].startswith("long_12m")
    assert body["alerts"][0]["alert"] == "deadline"


def test_starting_the_app_touches_no_database(tmp_path):
    # the database is migrated by hand (ql admin db migrate), so startup must work even when the database can't be reached
    from quantlab.api.app import create_app
    app = create_app(Settings(data_root=tmp_path, database_url="postgresql://nobody@127.0.0.1:9/none?connect_timeout=1", api_token="x"))
    with TestClient(app) as client:
        assert client.get("/health").json() == {"ok": True}


def test_the_real_app_mounts_the_task_routes(tmp_path):
    from quantlab.api.app import create_app
    app = create_app(Settings(data_root=tmp_path, database_url="postgresql:///unused", api_token="x"),
                     connect=lambda: None)
    client = TestClient(app)
    for path in ("/tasks/daily", "/tasks/watchdog", "/tasks/rollback"):
        assert client.post(path).status_code == 401, path          # the path exists, blocked without a token
    assert client.post("/tasks/nothing").status_code == 404
    assert client.get("/v1/feed").status_code == 404                # /v1 is gone


def test_daily_start_returns_at_once_and_starts_a_run(deps):
    """Cloud Scheduler waits at most 30 minutes; the pipeline takes about 40. /daily/start hands the run to a second request and returns 202."""
    from quantlab.core.settings import Settings
    from quantlab.jobs import http
    calls = []
    settings = Settings(data_root=Path("/nowhere"), api_token="t0ken")
    app = FastAPI()
    starter = lambda url, auth, as_of, call: calls.append((url, auth, as_of, call)) or {"started": True}   # noqa: E731
    app.include_router(http.build(settings, deps_factory=lambda: deps, starter=starter), dependencies=[Depends(require_token(settings))])
    c = TestClient(app, base_url="http://api.example")
    auth = {"Authorization": "Bearer t0ken"}
    r = c.post("/tasks/daily/start", params={"as_of": "2026-11-30"},
               headers={**auth, "X-Forwarded-Proto": "https", "User-Agent": "Google-Cloud-Scheduler"})
    assert r.status_code == 202 and r.json() == {"started": True, "as_of": "2026-11-30"}
    url, token, as_of, call = calls[0]
    assert (url, token, as_of) == ("https://api.example/", "Bearer t0ken", date(2026, 11, 30))   # called back over https, same token
    with deps.connect() as conn:                    # the call is recorded and its id handed to the run, which finishes the record
        row = conn.execute("select * from task_calls where call_id = %s", (call,)).fetchone()
    assert (row["task"], row["source"], row["state"], row["http_status"]) == ("daily", "scheduler", "running", 202)
    assert c.post("/tasks/daily/start").status_code == 401


def test_daily_start_passes_on_a_quick_answer(deps):
    """When the run answers within seconds (nothing to do, busy, or an error) the scheduler sees that answer, so an error still alerts."""
    from quantlab.core.settings import Settings
    from quantlab.jobs import http
    settings = Settings(data_root=Path("/nowhere"))
    for answer, code in (({"started": False, "status": 200, "body": {"state": "busy"}}, 200),
                         ({"started": False, "status": 500, "body": "Internal Server Error"}, 500)):
        app = FastAPI()
        app.include_router(http.build(settings, deps_factory=lambda: deps, starter=lambda *a, answer=answer: answer))
        r = TestClient(app).post("/tasks/daily/start")
        assert r.status_code == code
    assert r.json() == {"detail": "Internal Server Error"}


def test_start_waits_only_until_the_run_is_under_way(monkeypatch):
    import httpx

    from quantlab.jobs import start as start_mod

    def slow(url, **kw):
        assert url == "https://svc/tasks/daily" and kw["headers"] == {"Authorization": "Bearer x"}
        assert kw["params"] == {"as_of": "2026-11-30", "call": "c-1"}            # the call's record goes along
        raise httpx.ReadTimeout("no answer yet: the pipeline is running")
    monkeypatch.setattr(httpx, "post", slow)
    assert start_mod.start("https://svc/", "Bearer x", date(2026, 11, 30), "c-1") == {"started": True}
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(400, json={"detail": "not a trading day"}))
    assert start_mod.start("https://svc", None) == {"started": False, "status": 400, "body": {"detail": "not a trading day"}}


def test_ql_job_start(tmp_path, capsys):
    from argparse import Namespace

    import httpx

    from quantlab.cli.job import run_start
    from quantlab.core.settings import Settings
    sent = []
    post = lambda url, **kw: sent.append((url, kw["params"], kw["headers"])) or httpx.Response(202, json={"started": True})  # noqa: E731
    s = Settings(data_root=tmp_path, api_token="t0ken", api_url="https://svc")
    assert run_start(Namespace(task="daily", as_of=date(2026, 11, 30)), s, post) == 0
    assert sent == [("https://svc/tasks/daily/start", {"as_of": "2026-11-30"}, {"Authorization": "Bearer t0ken"})]
    assert run_start(Namespace(task="daily", as_of=None), Settings(data_root=tmp_path), post) == 2      # no token
    assert "~/.config/quantlab/prod.env" in capsys.readouterr().err


def test_every_call_is_recorded(deps, world):
    """task_calls keeps the calls that did nothing too (they leave no job_runs record): System > Pipeline draws the night from it."""
    from quantlab.core import task_calls
    client, auth = _client(deps)
    first = client.post("/tasks/daily", headers=auth).json()                                     # a manual run that did the work
    again = client.post("/tasks/daily", headers={**auth, "User-Agent": "Google-Cloud-Scheduler/1.0"}).json()   # nothing left
    client.post("/tasks/watchdog", headers=auth)                                                   # both files written: ok
    assert client.post("/tasks/daily", params={"as_of": "2026-11-26"}, headers=auth).status_code == 400
    with deps.connect() as conn:
        rows = conn.execute(f"select {task_calls.COLUMNS} from task_calls order by called_at").fetchall()
    assert [(r["task"], r["source"], r["state"]) for r in rows] == [
        ("daily", "manual", first["state"]), ("daily", "scheduler", again["state"]), ("watchdog", "manual", "ok"),
        ("daily", "manual", "error")]
    assert [s["name"] for s in rows[0]["detail"]["steps"]] == [s["name"] for s in first["steps"]]
    assert {s["state"] for s in rows[1]["detail"]["steps"]} == {"skipped"}
    assert rows[2]["detail"] == {"problems": []} and rows[3]["http_status"] == 400
    assert all(r["finished_at"] for r in rows)


def test_a_call_whose_run_answered_quickly_keeps_the_runs_state(deps):
    """/daily/start hands its record to /daily (call=); the quick answer's status is added, the run's own state stays."""
    from quantlab.core import task_calls
    seen = []

    def starter(url, auth, as_of, call):
        seen.append(call)
        task_calls.end(deps.connect, call, "busy", None, {"steps": []})          # what /tasks/daily does with call=
        return {"started": False, "status": 200, "body": {"state": "busy"}}
    app = FastAPI()
    app.include_router(http.build(Settings(data_root=Path("/nowhere")), deps_factory=lambda: deps, starter=starter))
    assert TestClient(app).post("/tasks/daily/start").json() == {"state": "busy"}
    app = FastAPI()                                  # the service failed before the run could record anything
    app.include_router(http.build(Settings(data_root=Path("/nowhere")), deps_factory=lambda: deps,
                                  starter=lambda url, auth, as_of, call: seen.append(call) or {"started": False, "status": 500, "body": "x"}))
    assert TestClient(app).post("/tasks/daily/start").status_code == 500
    with deps.connect() as conn:
        rows = {r["call_id"]: r for r in conn.execute("select * from task_calls").fetchall()}
    assert (rows[seen[0]]["state"], rows[seen[0]]["http_status"]) == ("busy", 200)
    assert (rows[seen[1]]["state"], rows[seen[1]]["http_status"]) == ("error", 500)


def test_a_record_that_cannot_be_written_does_not_stop_the_task(capsys):
    from quantlab.core import task_calls

    def broken():
        raise OSError("database unreachable")
    assert task_calls.begin(broken, "daily", "manual") is None
    task_calls.end(broken, "x", "done")
    assert "task_calls.not_recorded" in capsys.readouterr().out
