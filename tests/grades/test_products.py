"""两个产品：短期评级的发布不出现在 /v1/feed；/v1/short/feed 只有短期的。
先用 v1.build 直接挂两份测通道本身，再测 create_app 按登记表把两份都挂上（2026-11-25 短期对外）。"""
from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantlab.api import v1
from quantlab.api.app import create_app
from quantlab.core import settings
from quantlab.products.grades import admin

from .conftest import D, publish_day, register


def test_short_publications_stay_out_of_v1(connect):
    with connect() as c:
        register(c, "v1", "长期")
        register(c, "s1", "短期", product="grades_short")
        admin.set_primary(c, "v1", date(2026, 10, 30), "allen")
        admin.set_primary(c, "s1", date(2026, 10, 30), "allen")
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
    assert [i["model_version"] for i in served.get("/v1/short/feed").json()["items"]] == ["s1"]   # 按登记表挂上了
    assert [i["model_version"] for i in served.get("/v1/feed").json()["items"]] == ["v1"]
    assert served.get("/v1/short/grades/2026-11-03/s1").json()["model_version"] == "s1"


def test_unregistered_versions_still_show_in_ticker_history(connect):
    """旧库里可能有没登记过的版本的行（比如 v0、v2-test）：旧接口照样返回，新接口也照样返回。"""
    publish_day(connect, D, "v0", "primary")
    publish_day(connect, D, "v0-test", "test")
    c = TestClient(create_app(settings.load({}), connect=connect, migrate=False))
    assert {r["model_version"] for r in c.get("/v1/tickers/T001").json()["rows"]} == {"v0", "v0-test"}
