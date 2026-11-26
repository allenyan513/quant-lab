"""/v1 routes, with FastAPI's TestClient against a real Postgres. Acceptance for "the website changes not a line":
the assertions must not be loosened.

Moved from legends/qc-lab/tests/test_api.py. Only changed: import paths; the data-building helpers (publish_day
replaces the fake QC state machine); /tasks/grades was not moved, so test_tasks_grades_moves_one_step became the
run_model cases in test_job.py, and test_token's check of /tasks/grades became "it no longer exists" (until the old
scheduled job is stopped, calling the new service gets a 404 with no side effects).
"""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.core import settings

from .conftest import D0, D, publish_day, register


@pytest.fixture
def client(connect):
    from quantlab.sweetvaluelab import admin
    with connect() as c:
        register(c, "v1", "ROIC")
        register(c, "v2", "ROIC + earnings yield")
        admin.release(c, "v1", date(2026, 10, 30), "allen")
    for d in (D0, D):
        publish_day(connect, d, "v1", "primary")
        publish_day(connect, d, "v2", "shadow")        # v2's history (backfilled before releasing it): role shadow in the API
    return TestClient(create_app(settings.load({}), connect=connect, migrate=False))


def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_token(connect):
    c = TestClient(create_app(settings.load({"QCLAB_API_TOKEN": "s3cret"}), connect=connect, migrate=False))
    assert c.get("/v1/models").status_code == 401
    assert c.get("/v1/models", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/v1/models", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.post("/tasks/grades").status_code == 404          # the old service's scheduled-job endpoint, gone in the new one
    assert c.post("/tasks/datasets").status_code == 404
    assert c.get("/health").status_code == 200


def test_migrates_on_start(empty_pg):
    with TestClient(create_app(settings.load({"QCLAB_DATABASE_URL": empty_pg}))) as c:      # lifespan runs here
        assert c.get("/v1/models").json() == {"models": []}


def test_feed_pages_in_order(client):
    first = client.get("/v1/feed", params={"limit": 3}).json()
    assert [(i["as_of"], i["model_version"]) for i in first["items"]] == [("2026-11-02", "v1"), ("2026-11-02", "v2"), ("2026-11-03", "v1")]
    rest = client.get("/v1/feed", params={"after": first["next_after"]}).json()
    assert [i["model_version"] for i in rest["items"]] == ["v2"]
    assert client.get("/v1/feed", params={"after": rest["next_after"]}).json() == {"items": [], "next_after": rest["next_after"]}
    assert len(client.get("/v1/feed", params={"role": "primary"}).json()["items"]) == 2
    assert client.get("/v1/feed", params={"role": "boss"}).status_code == 400


def test_payload_by_key_with_etag(client):
    r = client.get("/v1/grades/2026-11-03/v1")
    assert r.status_code == 200 and r.json()["model_version"] == "v1" and r.json()["role"] == "primary"
    assert list(r.json())[:3] == ["schema_version", "as_of", "data_through"]          # stored in grades.py's order
    assert client.get("/v1/grades/2026-11-03/v1", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    assert client.get("/v1/grades/2026-11-04/v1").status_code == 404
    assert client.get("/v1/grades/latest").json()["as_of"] == "2026-11-03"
    assert client.get("/v1/grades/latest", params={"role": "shadow"}).json()["model_version"] == "v2"


def test_models_runs_tickers_status(client):
    models = client.get("/v1/models").json()["models"]
    assert [(m["model_version"], [a["role"] for a in m["assignments"]]) for m in models] == [("v1", ["primary"]), ("v2", [])]
    runs = client.get("/v1/runs", params={"from": "2026-11-03"}).json()["runs"]
    assert {r["model_version"] for r in runs} == {"v1", "v2"} and all("payload" not in r for r in runs)
    hist = client.get("/v1/tickers/t001", params={"model_version": "v1"}).json()
    assert hist["ticker"] == "T001" and [r["as_of"] for r in hist["rows"]] == ["2026-11-03", "2026-11-02"]
    assert hist["rows"][0]["grade"] == "S" and hist["rows"][0]["percentile"] == 100.0
    s = client.get("/v1/status", params={"as_of": "2026-11-03"}).json()
    assert (s["primary"], s["state"]) == ("v1", "published")
    s = client.get("/v1/status", params={"as_of": "2026-11-04"}).json()
    assert s["state"] == "not_started" and s["last_published"]["as_of"] == "2026-11-03"
    assert client.get("/v1/status", params={"as_of": "2026-11-08"}).json()["as_of"] == "2026-11-06"   # Sunday -> Friday


# -- new: fields are only added, never removed --


def test_runs_keep_the_qc_fields_and_add_versions(client):
    """/v1/runs keeps the QC-era fields (empty for new runs) and adds code_version, data_version."""
    run = client.get("/v1/runs").json()["runs"][0]
    for k in ("qc_project_id", "compile_id", "backtest_id", "code_hash", "selected_on"):
        assert k in run and run[k] is None
    assert run["code_version"] == "test" and "data_version" in run


def test_payload_is_served_as_stored(client, connect):
    """The body returned is the stored text (not re-encoded as JSON), the ETag is the content hash, with the published
    sequence number."""
    from quantlab.core import runs
    with connect() as c:
        row = runs.published(c, "grades", D, "v1", with_payload=True)
    r = client.get("/v1/grades/2026-11-03/v1")
    assert r.text == row["payload_text"]
    assert r.headers["etag"] == f'"{row["payload_hash"]}"' and r.headers["x-published-seq"] == str(row["published_seq"])
    assert r.headers["content-type"] == "application/json"
