"""plan 和 run_model，对着真的 Postgres、假数据的因子表、假模型。

旧的 legends/qc-lab/tests/test_grades_job.py 测的是等 QC 回测的状态机，按新的 run_model 重写；
判重和判冲突的用例保留（在这里和 test_publish.py）。
"""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.core import runs, settings
from quantlab.data.portal import DataPortal
from quantlab.products.grades import admin, job, store

from .conftest import fake_model, register

DAY = date(2025, 1, 2)
THROUGH = date(2024, 12, 31)
P = "grades"


@pytest.fixture
def features(store):
    return DataPortal(store, as_of=DAY).features(on=DAY, grid="D", only_universe=False)


@pytest.fixture
def models(monkeypatch):
    """v4 按 roic、v5 按 earnings_yield 打分的假模型；boom 打分时抛异常。"""
    def boom(x):
        raise RuntimeError("模型里的错")

    table = {"v4": fake_model("v4", "roic"), "v5": fake_model("v5", "earnings_yield"),
             "boom": fake_model("boom", score=boom), "s1": fake_model("s1", product="grades_short")}

    def get(version):
        return table[version]

    monkeypatch.setattr(job, "get_model", get)
    return table


@pytest.fixture
def reg(connect, models):
    with connect() as c:
        for v in ("v4", "v5", "boom"):
            register(c, v, f"假模型 {v}")
        admin.release(c, "v4", date(2024, 12, 1), "allen")
    return connect


def _run(connect, spec, features, **kw):
    return job.run_model(connect, P, spec, DAY, features, THROUGH, code_version="abc1234", data_version="20250101T0000",
                         **kw)


def test_plan_is_the_current_version(reg):
    with reg() as c:
        assert [(s["model_version"], s["role"]) for s in job.plan(c, P, DAY)] == [("v4", "primary")]
        assert [(s["model_version"], s["role"]) for s in job.plan(c, P, DAY, test=True)] == [("v4-test", "test")]
        assert [(s["model_version"], s["role"]) for s in job.plan(c, P, DAY, ["v5"], test=True)] == [("v5-test", "test")]
        assert job.plan(c, P, DAY, ["boom"], test=True) == [
            {"model_version": "boom-test", "role": "test", "schema_version": 2, "universe": "us_top3000_adv1m"}]
        assert job.plan(c, P, date(2024, 11, 29)) == []
        with pytest.raises(ValueError, match="不是当前版本"):
            job.plan(c, P, DAY, ["v5"])
        with pytest.raises(ValueError, match="还没有登记"):
            job.plan(c, P, DAY, ["v9"], test=True)
        with pytest.raises(ValueError, match="属于策略"):
            job.plan(c, "grades_short", DAY, ["v4"], test=True)


def test_publishes_and_records_the_run(reg, features, small_limits):
    step = _run(reg, {"model_version": "v4", "role": "primary"}, features)
    assert (step.model_version, step.role, step.state) == ("v4", "primary", "published") and step.seq
    with reg() as c:
        run = runs.published(c, P, DAY, "v4", with_payload=True)
    assert run["status"] == "succeeded" and run["code_version"] == "abc1234" and run["data_version"] == "20250101T0000"
    assert str(run["data_through"]) == "2024-12-31" and run["universe_name"] == "us_top3000_adv1m"
    assert '"role":"primary"' in run["payload_text"]


def test_already_published_is_skipped(reg, features, small_limits):
    spec = {"model_version": "v4", "role": "primary"}
    _run(reg, spec, features)
    assert _run(reg, spec, features).state == "skipped"
    with reg() as c:
        assert len(runs.search(c, P, model_version="v4")) == 1           # skipped 不记运行记录


def test_force_never_republishes(reg, features, small_limits):
    spec = {"model_version": "v4", "role": "primary"}
    first = _run(reg, spec, features)
    assert _run(reg, spec, features, force=True).state == "duplicate"
    changed = features.assign(roic=-features["roic"])
    assert _run(reg, spec, changed, force=True).state == "conflict"
    with reg() as c:
        assert runs.published(c, P, DAY, "v4")["published_seq"] == first.seq


def test_model_exception_is_internal_and_the_next_model_still_runs(reg, features, small_limits):
    steps = [_run(reg, {"model_version": v, "role": r}, features) for v, r in (("boom", "shadow"), ("v5", "shadow"))]
    assert [s.state for s in steps] == ["failed", "published"]
    assert steps[0].detail.startswith("internal: RuntimeError")
    with reg() as c:
        failed = runs.last_run(c, P, DAY, "boom")
    assert (failed["status"], failed["error_kind"]) == ("failed", "internal") and "模型里的错" in failed["error"]


def test_grade_error_is_model_error(reg, features, small_limits):
    step = _run(reg, {"model_version": "v4", "role": "primary"}, features.assign(in_universe=False))
    assert step.state == "failed" and step.detail.startswith("model_error")
    with reg() as c:
        assert runs.last_run(c, P, DAY, "v4")["error_kind"] == "model_error"
    assert _run(reg, {"model_version": "v9", "role": "test"}, features).detail.startswith("model_error: KeyError")


def test_validate_failure_does_not_publish(reg, features):
    """不放宽阈值时，假数据的股票池（几十只）通不过 validate：失败，不发布。"""
    step = _run(reg, {"model_version": "v4", "role": "primary"}, features)
    assert step.state == "failed" and step.detail.startswith("validate_failed: 股票池大小")
    with reg() as c:
        run = runs.last_run(c, P, DAY, "v4")
        assert (run["status"], run["error_kind"]) == ("failed", "validate_failed") and run["counts"]["S"] > 0
        assert runs.published(c, P, DAY, "v4") is None


def test_validate_compares_with_the_same_models_previous_day(reg, features, small_limits, monkeypatch):
    """previous 只取同一个模型上一个评级日的内容：v5 第一天没有 previous，不比换档。"""
    from quantlab.products.grades import daily
    seen = []
    real = daily.validate
    monkeypatch.setattr(job, "validate", lambda body, previous=None, **kw: seen.append(previous) or real(body, previous, **kw))
    _run(reg, {"model_version": "v4", "role": "primary"}, features)
    nxt = date(2025, 1, 3)
    job.run_model(reg, P, {"model_version": "v4", "role": "primary"}, nxt, features.assign(date=nxt), THROUGH,
                  code_version="x", data_version="y")
    job.run_model(reg, P, {"model_version": "v5", "role": "shadow"}, nxt, features.assign(date=nxt), THROUGH,
                  code_version="x", data_version="y")
    assert seen[0] is None and seen[1]["as_of"] == "2025-01-02" and seen[1]["model_version"] == "v4"
    assert seen[2] is None
    later = date(2025, 1, 7)                                   # 漏了 01-06：不和 01-03 比换档（会越积越多、一直卡住）
    job.run_model(reg, P, {"model_version": "v4", "role": "primary"}, later, features.assign(date=later), THROUGH,
                  code_version="x", data_version="y")
    assert seen[3] is None


def test_test_runs_are_not_in_the_feed(reg, features, small_limits, connect):
    with reg() as c:
        specs = job.plan(c, P, DAY, ["v4"], test=True)
    step = _run(reg, specs[0], features)
    assert (step.model_version, step.role, step.state) == ("v4-test", "test", "published")
    with reg() as c:
        body = runs.published(c, P, DAY, "v4-test", with_payload=True)["payload_text"]
    assert '"model_version":"v4-test"' in body and '"role":"test"' in body
    client = TestClient(create_app(settings.load({}), connect=connect, migrate=False))
    assert client.get("/v1/feed").json()["items"] == []                                  # 默认只有主模型和影子
    assert [i["model_version"] for i in client.get("/v1/feed", params={"role": "test"}).json()["items"]] == ["v4-test"]
    assert _run(reg, {"model_version": "v4", "role": "primary"}, features).state == "published"   # 不占正式版本的位置


def test_wrong_product_model_is_model_error(reg, features, small_limits):
    step = job.run_model(reg, P, {"model_version": "s1", "role": "test"}, DAY, features, THROUGH,
                         code_version="x", data_version="y")
    assert step.state == "failed" and "属于产品 grades_short" in step.detail


def test_exit_code():
    S = job.Step
    assert job.exit_code([S("v4", "primary", "published"), S("v5", "shadow", "duplicate")]) == 0
    assert job.exit_code([S("v4", "primary", "skipped"), S("v5", "shadow", "failed")]) == 1   # 补历史失败也算
    assert job.exit_code([S("v4", "primary", "conflict")]) == 1
    assert job.exit_code([S("v4-test", "test", "failed")]) == 1


def test_backfill_publishes_past_days_in_order(fresh_store, connect, models, small_limits):
    """回补：过去的几天按那一天的当前版本补发，日期从早到晚、序号跟着走；再跑一遍全是 skipped；没有当前版本的日子跳过。"""
    days = [date(2024, 12, 2), date(2024, 12, 3), date(2024, 12, 4)]
    with connect() as conn:
        register(conn, "v4", "测试")
        register(conn, "v5", "测试")
        admin.release(conn, "v4", days[1], "test")               # 12-03 起才有当前版本
        admin.release(conn, "v5", days[2], "test")
    seen = []
    kw = dict(code_version="t", on_day=lambda d, steps: seen.append((d, [s.model_version for s in steps])))
    out = job.backfill(connect, fresh_store, P, reversed(days), **kw)
    assert seen == [(days[0], []), (days[1], ["v4"]), (days[2], ["v5"])]
    assert [(d, s.model_version, s.role, s.state) for d, s in out] == [
        (days[1], "v4", "primary", "published"), (days[2], "v5", "primary", "published")]
    assert [s.seq for _, s in out] == sorted(s.seq for _, s in out)
    with connect() as conn:
        run = runs.published(conn, P, days[1], "v4")
        assert run["data_through"] == date(2024, 12, 2) and run["data_version"] == fresh_store.version   # 只看到前一天为止
    again = job.backfill(connect, fresh_store, P, days, code_version="t")
    assert {s.state for _, s in again} == {"skipped"}
    only = job.backfill(connect, fresh_store, P, days, ["v5"], code_version="t")
    assert [(d, s.model_version) for d, s in only] == [(days[2], "v5")]


def test_backfill_history_publishes_every_day_as_history(fresh_store, connect, models, small_limits):
    """补历史（发布新版本之前）：每一天都跑这个版本，role 是 HISTORY_ROLE，不管那天的当前版本是谁；
    已经发布过的日子不算因子表，直接 skipped。"""
    days = [date(2024, 12, 2), date(2024, 12, 3)]
    with connect() as conn:
        register(conn, "v4", "测试")
        register(conn, "v5", "测试")
        admin.release(conn, "v4", days[0], "test")
    out = job.backfill(connect, fresh_store, P, days, ["v5"], code_version="t", history=True)
    assert [(d, s.model_version, s.role, s.state) for d, s in out] == [
        (days[0], "v5", job.HISTORY_ROLE, "published"), (days[1], "v5", job.HISTORY_ROLE, "published")]
    with connect() as conn:
        assert store.primary_on(conn, P, days[1])["model_version"] == "v4"          # 当前版本没变
    again = job.backfill(connect, fresh_store, P, days, ["v5"], code_version="t", history=True)
    assert [s.state for _, s in again] == ["skipped", "skipped"]


def test_manual_publishing_needs_clean_code_and_the_lock(connect):
    """手动发布正式评级：代码带 -dirty 不行（测试角色可以）；流水线拿着锁时不行。"""
    from quantlab.core.db import advisory_lock
    from quantlab.jobs.daily import PIPELINE_LOCK
    from quantlab.products.grades.cli import publishing
    dirty, clean = settings.load({"QUANTLAB_CODE_VERSION": "abc1234-dirty"}), settings.load({"QUANTLAB_CODE_VERSION": "abc1234"})
    with pytest.raises(SystemExit, match="没提交的改动"), publishing(dirty, connect):
        pass
    with publishing(dirty, connect, test=True):
        pass
    with publishing(clean, connect):
        pass
    with connect() as other, advisory_lock(other, PIPELINE_LOCK) as got:
        assert got
        with pytest.raises(SystemExit, match="拿不到锁"), publishing(clean, connect):
            pass
