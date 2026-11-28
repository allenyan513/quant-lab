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
    from quantlab.contracts.errors import DataCheckFailed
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
    # the database is migrated by hand (ql db migrate), so startup must work even when the database can't be reached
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
    starter = lambda url, auth, as_of: calls.append((url, auth, as_of)) or {"started": True}   # noqa: E731
    app.include_router(http.build(settings, deps_factory=lambda: deps, starter=starter), dependencies=[Depends(require_token(settings))])
    c = TestClient(app, base_url="http://api.example")
    auth = {"Authorization": "Bearer t0ken"}
    r = c.post("/tasks/daily/start", params={"as_of": "2026-11-30"}, headers={**auth, "X-Forwarded-Proto": "https"})
    assert r.status_code == 202 and r.json() == {"started": True, "as_of": "2026-11-30"}
    assert calls == [("https://api.example/", "Bearer t0ken", date(2026, 11, 30))]   # called back over https, with the same token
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
        assert url == "https://svc/tasks/daily" and kw["params"] == {"as_of": "2026-11-30"} and kw["headers"] == {"Authorization": "Bearer x"}
        raise httpx.ReadTimeout("no answer yet: the pipeline is running")
    monkeypatch.setattr(httpx, "post", slow)
    assert start_mod.start("https://svc/", "Bearer x", date(2026, 11, 30)) == {"started": True}
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(400, json={"detail": "not a trading day"}))
    assert start_mod.start("https://svc", None) == {"started": False, "status": 400, "body": {"detail": "not a trading day"}}


def test_ql_job_start(tmp_path, capsys):
    from argparse import Namespace

    import httpx

    from quantlab.core.settings import Settings
    from quantlab.jobs.cli import run_start
    sent = []
    post = lambda url, **kw: sent.append((url, kw["params"], kw["headers"])) or httpx.Response(202, json={"started": True})  # noqa: E731
    s = Settings(data_root=tmp_path, api_token="t0ken", api_url="https://svc")
    assert run_start(Namespace(task="daily", as_of=date(2026, 11, 30)), s, post) == 0
    assert sent == [("https://svc/tasks/daily/start", {"as_of": "2026-11-30"}, {"Authorization": "Bearer t0ken"})]
    assert run_start(Namespace(task="daily", as_of=None), Settings(data_root=tmp_path), post) == 2      # no token
    assert ".env.prod" in capsys.readouterr().err
