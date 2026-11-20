"""/console 的页面，对着真的 Postgres：登录，以及每个页面都显示出发布了的东西。

从 legends/qc-lab/tests/test_console.py 搬来，断言不改。改了的只有：导入路径；建数据的辅助函数（publish_day 代替
假 QC 的状态机；runs.start 换成新签名）；把控制台的"今天"定在 2026-11-19（总览只显示最近 45 天，旧测试会随日期过期）。
"""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.api.console import routes as console_routes
from quantlab.api.console.routes import COOKIE, cookie_value
from quantlab.core import runs, settings
from quantlab.products.grades import admin, store

from .conftest import D0, D, publish_day, register

PRODUCT = "grades"
LEGACY = {"QUANTLAB_CONSOLE": "legacy"}     # M6 合并后 /console 默认是新界面；旧控制台只在回退时挂


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(console_routes, "_today", lambda: date(2026, 11, 19))


@pytest.fixture
def published(connect):
    """v1 主、v2 影子在 D0 和 D 都发布了（v2 的名次倒过来），外加一次失败的 v1 运行。"""
    with connect() as c:
        register(c, "v1", "ROIC")
        register(c, "v2", "ROIC + earnings yield")
        admin.set_primary(c, "v1", date(2026, 10, 30), "allen")
        admin.add_shadow(c, "v2", date(2026, 10, 30), "allen")
    for d in (D0, D):
        for mv, role in (("v1", "primary"), ("v2", "shadow")):
            publish_day(connect, d, mv, role,
                        ranks={f"T{i:03d}": (i if mv == "v1" else 251 - i) for i in range(1, 251)})
    with connect() as c:
        run_id, _ = runs.start(c, PRODUCT, date(2026, 11, 4), "v1", "primary", code_version="test")
        runs.finish(c, run_id, "failed", "node_busy", "no backtest node free")
        run_id, _ = runs.start(c, PRODUCT, D, "v2", "shadow", code_version="test")     # 发布以后又失败了一次
        runs.finish(c, run_id, "failed", "internal", "boom")
    return connect


@pytest.fixture
def client(published):
    return TestClient(create_app(settings.load(LEGACY), connect=published, migrate=False))


def test_sign_in_with_the_token(connect):
    c = TestClient(create_app(settings.load({**LEGACY, "QCLAB_API_TOKEN": "s3cret"}), connect=connect, migrate=False),
                   follow_redirects=False)
    r = c.get("/console")
    assert r.status_code == 303 and r.headers["location"] == "/console/login"
    assert c.get("/console/login").status_code == 200
    assert "token 不对" in c.post("/console/login", data={"token": "nope"}).text
    r = c.post("/console/login", data={"token": "s3cret"})
    assert r.status_code == 303 and r.cookies[COOKIE] == cookie_value("s3cret") != "s3cret"
    assert c.get("/console").status_code == 200
    assert c.get("/v1/models").status_code == 401          # cookie 只开控制台，不开 /v1
    c.get("/console/logout")
    assert c.get("/console").status_code == 303


def test_root_goes_to_the_console(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/console"


def test_overview_shows_each_day_and_model(client):
    html = client.get("/console").text
    assert "/console/day/2026-11-03/v1" in html and "/console/day/2026-11-02/v2" in html
    assert "failed:node_busy" in html
    assert "ROIC + earnings yield" in html
    assert "/console/day/2026-11-03/v2" in html and "boom" not in html       # 已发布的那次优先


def test_runs_filter(client):
    html = client.get("/console/runs", params={"status": "failed"}).text
    assert "no backtest node free" in html and "succeeded" not in html.split("<table>")[1]
    assert client.get("/console/runs", params={"model_version": "v2", "limit": 1}).text.count("<tr>") == 2


def test_day_page_filters_by_grade(client):
    html = client.get("/console/day/2026-11-03/v1", params={"grade": "S"}).text
    assert 'data-t="T001"' in html and 'data-t="T250"' not in html
    assert 'data-t="ZZZ"' in client.get("/console/day/2026-11-03/v1", params={"grade": "-"}).text
    assert client.get("/console/day/2026-11-03/v1", params={"grade": "X"}).status_code == 400
    assert client.get("/console/day/2026-11-05/v1").status_code == 404


def test_compare_counts_the_grade_crosstab(published, client):
    with published() as c:
        cross = {(r["grade_a"], r["grade_b"]): r["n"] for r in store.crosstab(c, D, "v1", "v2")}
        series = store.agreement(c, "v1", "v2")
    assert cross[("S", "D")] == 25 and cross[(None, None)] == 2 and ("S", "S") not in cross
    assert [s["as_of"] for s in series] == [D0, D]
    assert series[-1]["both_graded"] == 250 and series[-1]["rank_corr"] == pytest.approx(-1)
    html = client.get("/console/compare").text
    assert "排名相关系数" in html and "-1.000" in html


def test_ticker_history(client):
    html = client.get("/console/ticker", params={"t": " t001 "}).text
    assert "T001" in html and html.count("/console/day/") >= 4         # 两天 × 两个模型
    assert "没有任何已发布的评级" in client.get("/console/ticker", params={"t": "NOPE"}).text


# —— 新加的 ——


def test_new_runs_show_code_and_data_versions(client):
    """新的运行没有 QC 回测号，页面上显示代码版本（旧记录照旧显示回测号）。"""
    assert "代码 test" in client.get("/console/day/2026-11-03/v1").text
    assert "<td class=\"muted\">test</td>" in client.get("/console/runs").text


def test_seeded_database_pages_open(connect, store, monkeypatch):
    """用 M0 的 seed_database 造的库：五个页面都能打开（验收：ql web 起服务，旧控制台的五个页面都能打开）。"""
    from quantlab.testing.fixtures import seed_database
    with connect() as c:
        seeded = seed_database(c, store)
    last = seeded["days"][-1]
    c = TestClient(create_app(settings.load(LEGACY), connect=connect, migrate=False))
    monkeypatch.setattr(console_routes, "_today", lambda: last)      # 假数据的最后一天
    for path in ("/console", "/console/runs", f"/console/day/{last}/v4", "/console/compare",
                 "/console/ticker?t=C007"):
        r = c.get(path)
        assert r.status_code == 200, path
    assert f"/console/day/{last}/v5" in c.get("/console").text
