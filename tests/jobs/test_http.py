"""The endpoints on the service that trigger jobs (quantlab/jobs/http.py): this is what the GitHub Actions schedule calls."""
from datetime import date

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
