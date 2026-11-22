"""内部接口：鉴权、写操作、提供者不可用、策略文件、单页应用、和 M4 的 create_app 的装配。"""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.api.internal import auth
from quantlab.api.internal.providers import Lazy, missing

W = {"X-QuantLab": "1"}


# —— 鉴权 ——

ME = {"admin_email": "allen@example.com", "admin_password": "pw-123", "api_token": "secret"}
GOOD = {"email": "Allen@Example.com ", "password": "pw-123"}                # 邮箱不分大小写、两头的空格不算


def test_auth(world):
    c = world.client(**ME)
    assert c.get("/api/overview").status_code == 401
    assert c.get("/api/me").json() == {"signed_in": False, "auth": True}
    assert c.post("/api/login", json={"email": "allen@example.com", "password": "wrong"}, headers=W).status_code == 401
    assert c.post("/api/login", json={"email": "other@example.com", "password": "pw-123"}, headers=W).status_code == 401
    assert c.post("/api/login", json=GOOD).status_code == 403                         # 没有 X-QuantLab 头
    assert c.post("/api/login", json={"token": "secret"}, headers=W).status_code == 422   # 旧的令牌登录没有了
    r = c.post("/api/login", json=GOOD, headers=W)
    assert r.status_code == 200
    cookie = r.cookies[auth.COOKIE]
    assert cookie == auth.cookie_value("allen@example.com", "pw-123") and "pw-123" not in cookie
    assert "samesite=strict" in r.headers["set-cookie"].lower() and "httponly" in r.headers["set-cookie"].lower()
    assert c.get("/api/overview").status_code == 200                                  # cookie 留在 client 里
    assert c.post("/api/runs/daily", json={}).status_code == 403                      # 写操作要 X-QuantLab
    assert c.post("/api/runs/daily", json={}, headers=W).status_code == 200
    c.post("/api/logout", headers=W)
    c.cookies.clear()
    assert c.get("/api/overview").status_code == 401
    token = {"Authorization": "Bearer secret", **W}                                  # 令牌只能读，写操作要页面登录
    assert c.get("/api/overview", headers=token).status_code == 200
    r = c.post("/api/runs/daily", json={}, headers=token)
    assert r.status_code == 403 and "只能读" in r.json()["detail"]
    changed = world.client(**{**ME, "admin_password": "new-pw"})                      # 改了密码：旧的登录失效
    changed.cookies.set(auth.COOKIE, cookie)
    assert changed.get("/api/overview").status_code == 401
    bearer = world.client(**ME)
    assert bearer.get("/api/overview", headers={"Authorization": "Bearer secret"}).status_code == 200
    assert bearer.get("/api/overview", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_too_many_wrong_passwords_locks_login(world, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    c = world.client(**ME)
    bad = {"email": "allen@example.com", "password": "x"}
    attacker = {**W, "x-forwarded-for": "6.6.6.6"}
    for _ in range(auth.MAX_FAILURES):
        assert c.post("/api/login", json=bad, headers=attacker).status_code == 401
    locked = c.post("/api/login", json=GOOD, headers=attacker)                        # 这个来源：对的密码也不行
    assert locked.status_code == 429 and "分钟后再试" in locked.json()["detail"]
    assert c.post("/api/login", json=GOOD, headers={**W, "x-forwarded-for": "1.2.3.4"}).status_code == 200   # 别的来源不受影响
    c.cookies.clear()
    for _ in range(auth.MAX_FAILURES):
        c.post("/api/login", json=bad, headers=W)
    assert c.post("/api/login", json=GOOD, headers=W).status_code == 429
    now[0] += auth.LOCK_SECONDS + 1
    assert c.post("/api/login", json=GOOD, headers=W).status_code == 200


def test_token_without_password_never_opens_the_console(world):
    """云上只配了令牌、忘了配密码：页面登录不了（说明原因），不会变成谁都能看；令牌照样能用。"""
    c = world.client(api_token="secret")
    assert c.get("/api/me").json() == {"signed_in": False, "auth": True}
    r = c.post("/api/login", json=GOOD, headers=W)
    assert r.status_code == 401 and "QUANTLAB_ADMIN_PASSWORD" in r.json()["detail"]
    assert c.get("/api/overview").status_code == 401
    assert c.get("/api/overview", headers={"Authorization": "Bearer secret"}).status_code == 200
    only_password = world.client(admin_email="allen@example.com", admin_password="pw-123")
    assert only_password.get("/api/overview").status_code == 401
    assert only_password.post("/api/login", json=GOOD, headers=W).status_code == 200


def test_no_token_means_no_login_but_header_still_needed(world):
    c = world.client()
    assert c.get("/api/me").json() == {"signed_in": True, "auth": False}
    assert c.post("/api/runs/daily", json={}).status_code == 403


# —— 写操作 ——

def test_set_primary_needs_confirm_and_shows_up(fresh):
    c = fresh.client()
    start = fresh.last_day + timedelta(days=1)
    body = {"effective_from": str(start), "note": "测试", "confirm": "v4"}
    r = c.post("/api/models/v5/primary", json=body, headers=W)
    assert r.status_code == 400 and "v5" in r.json()["detail"]
    assert c.post("/api/models/v5/primary", json={**body, "confirm": "v5"}, headers=W).status_code == 200
    models = {m["model_version"]: m for m in c.get("/api/models").json()["models"]}
    assert models["v5"]["assignments"][-1]["role"] == "primary"
    assert models["v5"]["assignments"][-1]["set_by"] == "console"
    assert models["v4"]["assignments"][-1]["effective_to"] == str(fresh.last_day)
    assert models["v5"]["upcoming"][0]["effective_from"] == str(start)
    again = c.post("/api/models/v5/primary", json={**body, "confirm": "v5"}, headers=W)       # M4 的 AdminError
    assert again.status_code == 400 and "已经是主模型" in again.json()["detail"]
    assert c.post("/api/models/nope/primary", json={**body, "confirm": "nope"}, headers=W).status_code == 404


def test_grades_page_defaults_to_a_model_that_has_grades(fresh):
    """刚换了主模型、它一天都还没发布：评级页默认看最近发布过的那个模型，不是一张空页（2026-11-22 线上遇到的）。"""
    from quantlab.products.grades import admin
    c = fresh.client()
    assert c.get("/api/grades/days").json()["model"] == "v4"                       # 平时：主模型
    with fresh.connect() as conn:
        admin.add_model(conn, "v9", "grades", 2, "us_top3000_adv1m", "测试：还没发布过", "long_v5")
        admin.set_primary(conn, "v9", fresh.last_day + timedelta(days=1), "test")
    d = c.get("/api/grades/days").json()
    assert d["model"] in ("v4", "v5") and d["days"] and "v9" in d["models"]
    assert c.get("/api/grades/days?model=v9").json()["days"] == []                 # 明确选了它：照实是空的
    with fresh.connect() as conn:                                                   # v4 被换下去了；再给一个没发布过的影子
        admin.add_model(conn, "v8", "grades", 2, "us_top3000_adv1m", "测试：没发布过的影子", "long_v4")
        admin.add_shadow(conn, "v8", fresh.last_day + timedelta(days=1), "test")
    cmp = c.get(f"/api/grades/compare?a={d['model']}").json()
    assert cmp["b"] in ("v4", "v5") and cmp["b"] != d["model"] and cmp["series"]     # 不和没数据的 v8、v9 比


def test_shadow_and_end(fresh):
    c = fresh.client()
    day = str(fresh.last_day)
    assert c.post("/api/models/v5/shadow", json={"effective_from": day}, headers=W).status_code == 400   # 已经是影子
    assert c.post("/api/models/v5/end", json={"last_day": day}, headers=W).status_code == 200
    v5 = next(m for m in c.get("/api/models").json()["models"] if m["model_version"] == "v5")
    assert v5["assignments"][-1]["effective_to"] == day


def test_review_removes_suspect(fresh):
    c = fresh.client()
    before = c.get("/api/data/suspects?kind=cap").json()["suspects"]
    assert before, "假数据里应该有可疑市值（1 拆 4 那只）"
    s = before[0]
    r = c.post("/api/data/reviews", json={"kind": "cap", "sid": s["sid"], "day": s["date"], "last_day": s["last_date"],
                                          "verdict": "wrong", "note": "拆股没对上"}, headers=W)
    assert r.status_code == 200 and r.json()["days"] == s["days"]
    after = c.get("/api/data/suspects?kind=cap").json()["suspects"]
    assert (s["sid"], s["date"]) not in {(x["sid"], x["date"]) for x in after}
    reviews = c.get("/api/data/reviews?kind=cap").json()["reviews"]
    assert {r["verdict"] for r in reviews} == {"wrong"} and reviews[0]["note"] == "拆股没对上"
    assert reviews[0]["symbol"] == s["symbol"]


def test_issue_status(fresh):
    c = fresh.client()
    issue = c.get("/api/data/issues").json()["issues"][0]
    assert c.post(f"/api/data/issues/{issue['id']}", json={"status": "ignored", "note": "假的"}, headers=W).status_code == 200
    assert c.get("/api/data/issues").json()["issues"] == []
    done = c.get("/api/data/issues?status=all").json()["issues"][0]
    assert done["status"] == "ignored" and done["resolved_by"] == "console" and done["detail"]["note"] == "假的"
    assert c.post("/api/data/issues/9999", json={"status": "resolved"}, headers=W).status_code == 404


def test_daily_launch_passes_k13_args(fresh):
    c = fresh.client()
    r = c.post("/api/runs/daily", json={"as_of": "2024-12-31", "product": "grades", "models": ["v5", " "],
                                        "test": True, "force": True}, headers=W)
    assert r.status_code == 200
    assert fresh.jobs.calls[-1] == ("daily", ["--as-of", "2024-12-31", "--product", "grades", "--models", "v5",
                                              "--test", "--force"])
    assert c.get(f"/api/jobs/{r.json()['execution']}").json()["status"] == "running"
    assert c.post("/api/runs/daily", json={"product": "data"}, headers=W).status_code == 400


def test_backtest_launch(fresh):
    c = fresh.client()
    body = {"project": "grades_long", "start": "2020-01-01", "end": "2024-12-31", "params": {"model": "v4"}, "evaluate": 12}
    r = c.post("/api/backtests", json=body, headers=W)
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    kind, args = fresh.jobs.calls[-1]
    assert kind == "backtest" and args == ["--run-id", run_id, "--project", "grades_long", "--start", "2020-01-01",
                                           "--end", "2024-12-31", "--param", "model=v4", "--evaluate", "12"]
    row = c.get(f"/api/backtests/{run_id}").json()["experiment"]
    assert row["status"] == "queued" and row["execution"] == r.json()["execution"]
    assert c.post("/api/backtests", json={**body, "project": "../etc"}, headers=W).status_code == 400
    assert c.post("/api/backtests", json={**body, "end": "2019-01-01"}, headers=W).status_code == 400


# —— 提供者不可用 ——

def test_unavailable_provider_is_503_and_rest_works(fresh):
    c = fresh.client(grades=Lazy("quantlab.not_merged_yet", "评级查询（M4）"), launch=missing("启动任务（M5）"))
    r = c.get("/api/grades/days")
    assert r.status_code == 503 and r.json()["unavailable"] and "评级查询" in r.json()["detail"]
    assert c.get("/api/runs").status_code == 200
    assert c.get("/api/backtests").status_code == 200
    r = c.post("/api/runs/daily", json={}, headers=W)
    assert r.status_code == 503 and "启动任务" in r.json()["detail"]
    body = {"project": "grades_long", "start": "2020-01-01", "end": "2024-12-31"}
    assert c.post("/api/backtests", json=body, headers=W).status_code == 503
    failed = c.get("/api/backtests?status=failed").json()["backtests"]
    assert any((x["error"] or "").startswith("启动失败") for x in failed)          # 没有留下一条永远 queued 的


def test_no_data_root(fresh, tmp_path):
    c = TestClient(fresh.app(open_store=lambda: None))
    r = c.get("/api/data/tables")
    assert r.status_code == 503 and "数据目录" in r.json()["detail"]
    assert c.get("/api/overview").json()["data"]["version"] is None


def test_launch_module_missing_is_unavailable(fresh):
    from quantlab.api.internal.providers import real_providers
    p = real_providers(fresh.settings, fresh.connect)
    c = TestClient(fresh.app(launch=p.launch))
    r = c.post("/api/runs/daily", json={}, headers=W)
    assert r.status_code == 503                                                     # M5 的 launch 是 B 阶段


# —— 策略文件 ——

def test_strategy_files(world):
    c = world.client()
    names = {s["name"] for s in c.get("/api/strategies").json()["strategies"]}
    assert {"grades_long", "legacy_stock_grades"} <= names
    ok = c.get("/api/strategies/grades_long/files/main.py")
    assert ok.status_code == 200 and "class GradesLong" in ok.text
    assert c.get("/api/strategies/legacy_stock_grades/files/config.json").status_code == 200
    for bad in ("/api/strategies/grades_long/files/..%2F..%2Fpyproject.toml",
                "/api/strategies/grades_long/files/..%2Flegacy_stock_grades%2Fmain.py",
                "/api/strategies/..%2Fquantlab/files/cli.py",
                "/api/strategies/grades_long/files/%2Fetc%2Fpasswd"):
        assert c.get(bad).status_code in (400, 404), bad
    assert c.get("/api/strategies/legacy_stock_grades/files/../../pyproject.toml").status_code in (400, 404)
    assert c.get("/api/strategies/grades_long/files/nope.py").status_code == 404
    assert c.get("/api/strategies/grades_long/files/README.md").status_code == 400


def test_run_ids_are_checked(world):
    c = world.client()
    assert c.get("/api/backtests/..%2F..%2Fetc/log").status_code in (400, 404)
    assert c.get("/api/backtests/nope").status_code == 404
    assert c.get("/api/runs/not-a-uuid").status_code == 400


# —— 单页应用 ——

def test_spa(world, tmp_path):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>新界面</html>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    c = TestClient(world.app(static=static))
    for path in ("/console", "/console/", "/console/grades/2025-01-02/v4", "/console/data/review"):
        r = c.get(path)
        assert r.status_code == 200 and "新界面" in r.text, path
    assert c.get("/console/assets/app.js").text == "console.log(1)"
    assert c.get("/console/assets/missing.js").status_code == 404
    r = c.get("/api/no-such-thing")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
    assert c.get("/console/..%2F..%2Fpyproject.toml").status_code in (200, 404)
    assert "[project]" not in c.get("/console/..%2F..%2Fpyproject.toml").text


def test_spa_without_build(world, tmp_path):
    r = TestClient(world.app(static=tmp_path / "nothing")).get("/console/models")
    assert r.status_code == 200 and "pnpm build" in r.text


# —— 和 M4 的 create_app 的装配——

def test_create_app_mounts_internal(world):
    c = TestClient(create_app(world.settings, world.connect, migrate=False))
    assert c.get("/api/me").status_code == 200
    assert c.get("/v1/models").status_code == 200


# —— 读接口的几个要点 ——

def test_overview(world):
    o = world.client().get("/api/overview").json()
    grades = next(p for p in o["products"] if p["product"] == "grades")
    assert grades["primary"] == "v4" and grades["state"] == "published" and grades["published_at"]
    assert o["data"]["checks"]["warn_failed"] == 1 and o["data"]["checks"]["block_failed"] == 0
    assert {c["product"] for c in o["board"]} >= {"grades", "data"}
    assert any(a["kind"] == "issues" for a in o["alerts"])


def test_grades_day_filters(world):
    c = world.client()
    rows = c.get(f"/api/grades/{world.last_day}/v4").json()["rows"]
    s = c.get(f"/api/grades/{world.last_day}/v4?grade=S").json()["rows"]
    assert s and {r["grade"] for r in s} == {"S"} and len(s) < len(rows)
    t = rows[0]["ticker"]
    assert {r["ticker"] for r in c.get(f"/api/grades/{world.last_day}/v4?q={t.lower()}").json()["rows"]} == {t}
    assert c.get(f"/api/grades/{world.last_day}/v4?grade=X").status_code == 400
    assert c.get("/api/grades/2001-01-02/v4").status_code == 404


def test_grades_day_has_company_sector_and_cap(world):
    rows = world.client().get(f"/api/grades/{world.last_day}/v4").json()["rows"]
    named = [r for r in rows if r["name"]]
    assert len(named) == len(rows)                                  # 假数据里每只都有名字
    assert all(r["market_cap"] and r["market_cap"] > 0 for r in rows)
    assert {"name", "sector", "market_cap"} <= set(rows[0])


def test_grades_day_without_data_root_still_works(fresh):
    c = TestClient(fresh.app(open_store=lambda: None))
    rows = c.get(f"/api/grades/{fresh.last_day}/v4").json()["rows"]
    assert rows and rows[0]["name"] is None and rows[0]["market_cap"] is None


def test_compare_and_ticker(world):
    c = world.client()
    cmp = c.get("/api/grades/compare?a=v4&b=v5").json()
    assert cmp["series"] and cmp["date"] == str(world.last_day) and sum(x["n"] for x in cmp["crosstab"]) > 0
    # 和 ql grades compare 同一份口径（M4 的 compare.compare）
    from quantlab.products.grades import compare as m4
    with world.connect() as conn:
        want = m4.compare(conn, (world.last_day, "v4"), (world.last_day, "v5"))
    got = cmp["summary"]
    assert got["overlap"] == want["universe"]["overlap"] and got["same_grade"] == want["same_grade"]
    assert got["within_one"] == want["within_one"] and got["rank_corr"] == want["rank_corr"]
    ticker = c.get(f"/api/grades/{world.last_day}/v4?grade=S").json()["rows"][0]["ticker"]
    t = c.get(f"/api/tickers/{ticker.lower()}").json()
    assert t["ticker"] == ticker and set(t["models"]) == {"v4", "v5"}
    assert t["company"]["name"] and t["company"]["market_cap"] > 0


def test_backtest_detail_files(world):
    c = world.client()
    bt = "20250101T120000-000000"
    d = c.get(f"/api/backtests/{bt}").json()
    assert d["summary"]["main"] is not None and d["has_evaluation"] and d["grade_days"]
    log = c.get(f"/api/backtests/{bt}/log?tail=2").json()
    assert len(log["lines"]) == 2 and log["total"] > 2
    failed = c.get("/api/backtests/20250103T120000-000002").json()
    assert failed["summary"] is None and failed["experiment"]["status"] == "failed"
    assert c.get("/api/backtests/20250103T120000-000002/evaluation").status_code == 404
    listed = c.get("/api/backtests").json()["backtests"]
    assert all(x["start"] for x in listed)


def test_factors_and_studies(world):
    c = world.client()
    f = {x["name"]: x for x in c.get("/api/factors").json()["factors"]}
    assert f["roic"]["coverage"] > 0 and f["roic"]["latest"]["summary"]["main"] is not None
    s = c.get("/api/studies").json()
    assert s["groups"][0]["name"] == "single_factor" and s["groups"][0]["trials"] == 1


def test_security(world):
    from quantlab.testing import cases
    c = world.client()
    sec = c.get(f"/api/data/securities/C{cases.RESTATED:03d}").json()
    assert sec["prices"] and len(sec["prices"]) <= 250 and sec["statements"]
    old = c.get(f"/api/data/securities/{cases.OLD_SYMBOL}").json()               # 用过的代码也能找到
    assert old["sid"] == cases.RENAMED
    assert c.get("/api/data/securities/NOPE").status_code == 404


def test_compare_default_other_prefers_models_with_a_role():
    """对比页没指定 B：先选影子，再选还有角色的，最后才是排在前面的停用模型（以前默认成了停用的 v1）。"""
    from quantlab.api.internal.grades import _default_other

    class G:
        def __init__(self, roles):
            self.roles = roles          # 模型 → 现在的角色

        def open_assignment(self, conn, product, role=None, model_version=None):
            for m, r in self.roles.items():
                if (role is None or r == role) and (model_version is None or m == model_version):
                    return {"model_version": m, "role": r}
            return None

        def published_days(self, conn, model, limit):   # 这个假的里每个模型都发布过同一天
            return ["2026-11-20"]

    models = ["v1", "v2", "v4", "v5"]
    assert _default_other(None, G({"v5": "primary", "v4": "shadow"}), "grades", models, "v5") == "v4"
    assert _default_other(None, G({"v5": "primary", "v4": "test"}), "grades", models, "v5") == "v4"
    assert _default_other(None, G({"v5": "primary"}), "grades", models, "v5") == "v1"
    assert _default_other(None, G({"v5": "primary", "v4": "shadow"}), "grades", models, "v4") == "v5"


def test_compare_series_cached_matches_store(world):
    """一致程度按日子缓存在 app 里：第一次、第二次、带 from/to 的结果都和直接查 M4 store 的一样。"""
    from quantlab.products.grades import store as m4
    c = world.client()
    with world.connect() as conn:
        want = [{**r, "as_of": str(r["as_of"])} for r in m4.agreement(conn, "v4", "v5")]
    assert want
    for _ in range(2):
        got = c.get("/api/grades/compare?a=v4&b=v5").json()["series"]
        assert got == want
    first = want[1]["as_of"]
    got = c.get(f"/api/grades/compare?a=v4&b=v5&from={first}").json()["series"]
    assert got == [r for r in want if r["as_of"] >= first]


def test_products_registry_and_studies_by_product(world):
    """策略的登记表给后台当导航；研究按登记的名字归到策略下面。"""
    from quantlab.products import registry
    c = world.client()
    ps = {p["key"]: p for p in c.get("/api/products").json()["products"]}
    assert list(ps) == ["grades", "grades_short"] and ps["grades"]["needs_primary"] and not ps["grades_short"]["needs_primary"]
    assert ps["grades"]["v1_prefix"] == "/v1" and ps["grades_short"]["v1_prefix"] is None
    assert registry.of_study("short_ml_signal") == "grades_short" and registry.of_study("single_factor") == "grades"
    assert registry.of_study("something_else") is None
    everything = c.get("/api/studies").json()
    assert everything["studies"] and all("product" in s for s in everything["studies"])
    long = c.get("/api/studies?product=grades").json()
    assert long["studies"] and {s["product"] for s in long["studies"]} == {"grades"}
    assert {g["product"] for g in long["groups"]} == {"grades"}
    assert c.get("/api/studies?product=grades_short").json() == {"studies": [], "groups": []}
    none = c.get("/api/studies?product=-").json()                                  # 没归到任何策略的
    assert {x["product"] for x in none["studies"]} <= {None}


def test_registry_drives_the_rules():
    from quantlab.jobs.watchdog import PRODUCTS_WITH_PRIMARY
    from quantlab.products import registry
    from quantlab.products.grades import PRODUCTS
    from quantlab.products.grades.daily import MAX_DAILY_CHANGED_BY_PRODUCT
    assert PRODUCTS == ("grades", "grades_short") == registry.keys()
    assert PRODUCTS_WITH_PRIMARY == ("grades",)
    assert MAX_DAILY_CHANGED_BY_PRODUCT == {"grades": 0.4, "grades_short": 0.6}
    with pytest.raises(KeyError, match="没有策略"):
        registry.get("nope")


def test_edge_secret_only_lets_the_worker_in(world):
    """配了 QUANTLAB_EDGE_SECRET：后台只认带 x-edge-secret 的请求（Cloudflare 的 Worker 转发时带上）。"""
    c = world.client(edge_secret="edge-1")
    assert c.get("/api/me").status_code == 403 and c.get("/console/").status_code == 403
    assert c.get("/api/me", headers={"x-edge-secret": "wrong"}).status_code == 403
    assert c.get("/api/me", headers={"x-edge-secret": "edge-1"}).status_code == 200
    assert world.client().get("/api/me").status_code == 200                       # 没配：照旧


def test_cannot_launch_means_no_queued_rows(world, fresh):
    """后台还不能发起任务：接口说清楚去哪做，不再先登记一行注定失败的回测。"""
    c = fresh.client(can_launch=lambda: False)
    assert c.get("/api/capabilities").json()["launch"] is False
    before = len(c.get("/api/backtests").json()["backtests"])
    body = {"project": "grades_long", "start": "2020-01-01", "end": "2024-12-31"}
    r = c.post("/api/backtests", json=body, headers=W)
    assert r.status_code == 503 and "ql backtest" in r.json()["detail"]
    assert len(c.get("/api/backtests").json()["backtests"]) == before
    r = c.post("/api/runs/daily", json={}, headers=W)
    assert r.status_code == 503 and "GitHub Actions" in r.json()["detail"]


def test_backtests_filtered_by_product(world):
    c = world.client()
    long = c.get("/api/backtests?product=grades").json()
    assert {b["name"] for b in long["backtests"]} <= {"grades_long", "legacy_stock_grades"}
    assert c.get("/api/backtests?product=grades_short").json()["backtests"] == []
