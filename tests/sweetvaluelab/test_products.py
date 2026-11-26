"""Two products: short grade publications don't show up in /v1/feed; /v1/short/feed has only the short ones.
First mount two copies with v1.build directly to test the channels themselves, then test that create_app mounts both
from the registry (short grades public since 2026-11-25)."""
from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.core import settings
from quantlab.sweetvaluelab import admin, v1

from .conftest import D, publish_day, register


def test_short_publications_stay_out_of_v1(connect):
    with connect() as c:
        register(c, "v1", "long")
        register(c, "s1", "short", product="grades_short")
        admin.release(c, "v1", date(2026, 10, 30), "allen")
        admin.release(c, "s1", date(2026, 10, 30), "allen")
    publish_day(connect, D, "v1", "primary")
    publish_day(connect, D, "s1", "primary", product="grades_short")

    app = FastAPI()
    app.include_router(v1.build(connect, "grades", "/v1"))
    app.include_router(v1.build(connect, "grades_short", "/v1/short"))
    c = TestClient(app)
    assert [i["model_version"] for i in c.get("/v1/feed").json()["items"]] == ["v1"]
    assert [i["model_version"] for i in c.get("/v1/short/feed").json()["items"]] == ["s1"]
    assert c.get("/v1/grades/2026-11-03/s1").status_code == 404
    assert c.get("/v1/short/grades/2026-11-03/s1").json()["model_version"] == "s1"
    assert [m["model_version"] for m in c.get("/v1/models").json()["models"]] == ["v1"]
    assert [m["model_version"] for m in c.get("/v1/short/models").json()["models"]] == ["s1"]
    assert c.get("/v1/status", params={"as_of": "2026-11-03"}).json()["primary"] == "v1"
    assert c.get("/v1/short/status", params={"as_of": "2026-11-03"}).json()["primary"] == "s1"
    assert {r["model_version"] for r in c.get("/v1/tickers/T001").json()["rows"]} == {"v1"}
    assert {r["model_version"] for r in c.get("/v1/short/tickers/T001").json()["rows"]} == {"s1"}
    assert {r["model_version"] for r in c.get("/v1/runs").json()["runs"]} == {"v1"}

    served = TestClient(create_app(settings.load({}), connect=connect, migrate=False))
    assert [i["model_version"] for i in served.get("/v1/short/feed").json()["items"]] == ["s1"]   # mounted from the registry
    assert [i["model_version"] for i in served.get("/v1/feed").json()["items"]] == ["v1"]
    assert served.get("/v1/short/grades/2026-11-03/s1").json()["model_version"] == "s1"


def test_unregistered_versions_still_show_in_ticker_history(connect):
    """The old database may have rows of never-registered versions (e.g. v0, v2-test): the old API returned them, and
    so does the new one."""
    publish_day(connect, D, "v0", "primary")
    publish_day(connect, D, "v0-test", "test")
    c = TestClient(create_app(settings.load({}), connect=connect, migrate=False))
    assert {r["model_version"] for r in c.get("/v1/tickers/T001").json()["rows"]} == {"v0", "v0-test"}
