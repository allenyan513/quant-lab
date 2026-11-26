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
    assert [s["name"] for s in body["steps"]] == ["data", "features", "grades:v5"]
    again = client.post("/tasks/daily", params={"as_of": "2026-11-20", "test": True, "models": "v5"}, headers=auth).json()
    assert [s["name"] for s in again["steps"]][-1] == "grades:v5-test"


def test_daily_returns_the_alerts_it_fired(deps, world):
    world.results["v5"] = "conflict"
    client, auth = _client(deps)
    body = client.post("/tasks/daily", headers=auth).json()
    assert body["state"] == "failed" and [a["alert"] for a in body["alerts"]] == ["conflict"]


def test_daily_bad_day_is_400(deps):
    client, auth = _client(deps)
    r = client.post("/tasks/daily", params={"as_of": date(2026, 11, 26).isoformat()}, headers=auth)
    assert r.status_code == 400 and "not a trading day" in r.json()["detail"]


def test_watchdog_reports_problems(deps, monkeypatch):
    from quantlab.sweetvaluelab import watchdog
    monkeypatch.setattr(watchdog, "PRODUCTS_WITH_PRIMARY", ("grades",))       # only look at the long-term one
    client, auth = _client(deps)
    body = client.post("/tasks/watchdog", headers=auth).json()
    assert len(body["problems"]) == 1 and body["alerts"][0]["alert"] == "deadline"


def test_the_real_app_mounts_the_task_routes(tmp_path):
    from quantlab.api.app import create_app
    app = create_app(Settings(data_root=tmp_path, database_url="postgresql:///unused", api_token="x"),
                     connect=lambda: None, migrate=False)
    client = TestClient(app)
    for path in ("/tasks/daily", "/tasks/watchdog", "/tasks/rollback"):
        assert client.post(path).status_code == 401, path          # the path exists, blocked without a token
    assert client.post("/tasks/nothing").status_code == 404
