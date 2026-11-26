"""/v1 和旧服务逐字节对照（"网站一行不改"的验收之一）。

tests/grades/legacy/responses.json 是旧服务（legends/qc-lab 的代码，没改过一行）对着 seed.sql 那份旧库的真实返回，
录法见 legacy/capture.py。这里把同一份 seed.sql 装进一个只迁移到 004 的库（线上旧库的样子），再迁移到最新
（005、010 …，接管时线上库会经历的），起新服务，发同样的请求，逐个比：状态码、ETag、X-Published-Seq、Content-Type
相同，正文去掉约定的新字段以后逐字节相同。
"""
import json
import shutil
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.core import db, settings

from .legacy.requests import CONDITIONAL, REQUESTS, differences, record

HERE = Path(__file__).parent / "legacy"

# 有意的差别：旧服务有、新服务按设计去掉了的
KNOWN = {"/tasks/grades": "旧服务的定时任务入口（POST），新服务不再有：旧的返回 405，新的返回 404"}
NOT_FORMAT = ("036_",)       # 只改数据的迁移：跑了 /v1/models 里影子的 effective_to 就不是 null 了，这是有意的


@pytest.fixture(scope="module")
def legacy():
    return json.loads((HERE / "responses.json").read_text())


@pytest.fixture
def client(empty_pg, tmp_path):
    with db.connect(empty_pg) as c:           # 和 Neon 一样用 UTC：时间的写法才逐字节一样
        c.execute("do $$ begin execute format('alter database %I set timezone to ''UTC''', current_database()); end $$")
    old = tmp_path / "sql"
    old.mkdir()
    for p in sorted(db.SQL_DIR.glob("00[1-4]_*.sql")):
        shutil.copy(p, old / p.name)
    db.migrate(empty_pg, old)
    with db.connect(empty_pg) as c:
        c.execute((HERE / "seed.sql").read_text())
    full = tmp_path / "sql_full"                # 036 只改数据（把还开着的影子结束掉），不改格式：对照时不跑它
    full.mkdir()
    for p in sorted(db.SQL_DIR.glob("*.sql")):
        if not p.name.startswith(NOT_FORMAT):
            shutil.copy(p, full / p.name)
    applied = db.migrate(empty_pg, full)
    assert 5 in applied and 10 in applied
    return TestClient(create_app(settings.load({}), connect=partial(db.connect, empty_pg), migrate=False))


def test_every_request_matches_the_old_service(client, legacy):
    assert set(legacy) == set(REQUESTS) | {f"{p} If-None-Match" for p, _, _ in CONDITIONAL}
    problems = {}
    for path in REQUESTS:
        r = client.get(path)
        diff = differences(path, legacy[path], record(r.status_code, r.headers, r.content))
        if diff and path not in KNOWN:
            problems[path] = diff
    for path, _, _ in CONDITIONAL:
        etag = client.get(path).headers.get("etag")
        r = client.get(path, headers={"If-None-Match": etag})
        key = f"{path} If-None-Match"
        diff = differences(key, legacy[key], record(r.status_code, r.headers, r.content))
        if diff:
            problems[key] = diff
    assert problems == {}


def test_known_differences_are_what_we_think(client, legacy):
    assert legacy["/tasks/grades"]["status"] == 405 and client.get("/tasks/grades").status_code == 404


def test_new_fields_are_there(client):
    """新加的字段确实在：模型的 product（旧记录都是 grades）、model_file；运行记录的 code_version、data_version。"""
    m = client.get("/v1/models").json()["models"][0]
    assert list(m)[-3:] == ["product", "model_file", "assignments"] and m["product"] == "grades"
    run = client.get("/v1/runs").json()["runs"][0]
    assert list(run)[-2:] == ["code_version", "data_version"] and run["code_version"] is None

