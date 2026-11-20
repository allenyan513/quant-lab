"""/v1 的路由，用 FastAPI 的 TestClient 对着真的 Postgres。"网站一行不改"的验收：断言不许放松。

从 legends/qc-lab/tests/test_api.py 搬来。改了的只有：导入路径；建数据的辅助函数（publish_day 代替假 QC 的状态机）；
/tasks/grades 不搬了（M4 文档第 7 节），所以 test_tasks_grades_moves_one_step 换成了 test_job.py 里 run_model 的用例，
test_token 里对 /tasks/grades 的检查改成"它不存在了"（旧的定时任务停掉之前调到新服务得到 404，没有副作用）。
"""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.core import settings

from .conftest import D0, D, publish_day, register


@pytest.fixture
def client(connect):
    from quantlab.products.grades import admin
    with connect() as c:
        register(c, "v1", "ROIC")
        register(c, "v2", "ROIC + earnings yield")
        admin.set_primary(c, "v1", date(2026, 10, 30), "allen")
        admin.add_shadow(c, "v2", date(2026, 10, 30), "allen")
    for d in (D0, D):
        publish_day(connect, d, "v1", "primary")
        publish_day(connect, d, "v2", "shadow")
    return TestClient(create_app(settings.load({}), connect=connect, migrate=False))


def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_token(connect):
    c = TestClient(create_app(settings.load({"QCLAB_API_TOKEN": "s3cret"}), connect=connect, migrate=False))
    assert c.get("/v1/models").status_code == 401
    assert c.get("/v1/models", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/v1/models", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.post("/tasks/grades").status_code == 404          # 旧服务的定时任务入口，新服务不再有
    assert c.post("/tasks/datasets").status_code == 404
    assert c.get("/health").status_code == 200


def test_migrates_on_start(empty_pg):
    with TestClient(create_app(settings.load({"QCLAB_DATABASE_URL": empty_pg}))) as c:      # lifespan 在这里跑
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
    assert list(r.json())[:3] == ["schema_version", "as_of", "data_through"]          # 按 grades.py 的顺序存
    assert client.get("/v1/grades/2026-11-03/v1", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    assert client.get("/v1/grades/2026-11-04/v1").status_code == 404
    assert client.get("/v1/grades/latest").json()["as_of"] == "2026-11-03"
    assert client.get("/v1/grades/latest", params={"role": "shadow"}).json()["model_version"] == "v2"


def test_models_runs_tickers_status(client):
    models = client.get("/v1/models").json()["models"]
    assert [(m["model_version"], m["assignments"][0]["role"]) for m in models] == [("v1", "primary"), ("v2", "shadow")]
    runs = client.get("/v1/runs", params={"from": "2026-11-03"}).json()["runs"]
    assert {r["model_version"] for r in runs} == {"v1", "v2"} and all("payload" not in r for r in runs)
    hist = client.get("/v1/tickers/t001", params={"model_version": "v1"}).json()
    assert hist["ticker"] == "T001" and [r["as_of"] for r in hist["rows"]] == ["2026-11-03", "2026-11-02"]
    assert hist["rows"][0]["grade"] == "S" and hist["rows"][0]["percentile"] == 100.0
    s = client.get("/v1/status", params={"as_of": "2026-11-03"}).json()
    assert (s["primary"], s["state"]) == ("v1", "published")
    s = client.get("/v1/status", params={"as_of": "2026-11-04"}).json()
    assert s["state"] == "not_started" and s["last_published"]["as_of"] == "2026-11-03"
    assert client.get("/v1/status", params={"as_of": "2026-11-08"}).json()["as_of"] == "2026-11-06"   # 星期天 -> 星期五


# —— 新加的：字段只加不减 ——


def test_runs_keep_the_qc_fields_and_add_versions(client):
    """/v1/runs 里 QC 时期的字段保留（新的运行这些是空），新加 code_version、data_version。"""
    run = client.get("/v1/runs").json()["runs"][0]
    for k in ("qc_project_id", "compile_id", "backtest_id", "code_hash", "selected_on"):
        assert k in run and run[k] is None
    assert run["code_version"] == "test" and "data_version" in run


def test_payload_is_served_as_stored(client, connect):
    """返回的正文就是存进去的原文（不经过 JSON 重新编码），ETag 是内容哈希，带发布序号。"""
    from quantlab.core import runs
    with connect() as c:
        row = runs.published(c, "grades", D, "v1", with_payload=True)
    r = client.get("/v1/grades/2026-11-03/v1")
    assert r.text == row["payload_text"]
    assert r.headers["etag"] == f'"{row["payload_hash"]}"' and r.headers["x-published-seq"] == str(row["published_seq"])
    assert r.headers["content-type"] == "application/json"
