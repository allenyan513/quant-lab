"""每日流水线：顺序、幂等、等数据、检查不过、模型失败、互斥、评级日、补跑。"""
import json
import threading
from datetime import date, datetime

import pytest
from pipeline_world import AS_OF, DATA_DAY, alerts_in, make_deps

from quantlab.contracts.errors import DataCheckFailed, DataNotReady, StoreConflict
from quantlab.core import NY, runs
from quantlab.jobs import daily


def _records(connect, product):
    with connect() as conn:
        return runs.search(conn, product)


def test_runs_every_step_in_order(deps, world, connect, capsys):
    out = daily.run(deps)
    assert (out.as_of, out.data_day, out.state, out.exit_code()) == (AS_OF, DATA_DAY, "done", 0)
    assert world.calls == [f"update:{DATA_DAY}", f"features:{AS_OF}", f"load:{AS_OF}", "plan:grades",
                           "model:v5", "model:v4"]                                  # 主模型在前
    assert [(s["name"], s["state"]) for s in out.steps] == [
        ("data", "done"), ("features", "done"), ("grades:v5", "published"), ("grades:v4", "published")]
    assert "FMP 42 次调用" in out.steps[0]["detail"] and out.steps[0]["fmp_calls"] == 42
    # 运行记录：数据和因子各一条，都成功，记了代码版本、数据版本、执行名
    [data] = _records(connect, "data")
    assert (data["as_of"], data["model_version"], data["status"], data["data_version"]) == (
        DATA_DAY, "-", "succeeded", f"v-data-{DATA_DAY}")
    assert (data["code_version"], data["execution"], data["data_through"]) == ("test", "exec-1", DATA_DAY)
    [feat] = _records(connect, "features")
    assert (feat["as_of"], feat["status"], feat["data_version"]) == (AS_OF, "succeeded", f"v-features-{AS_OF}")
    # 检查结果和待复核问题交给了 data.quality 的落库函数
    assert world.checks_saved == [(DATA_DAY, f"v-data-{DATA_DAY}", ["prices.coverage", "cap.suspects"])]
    assert len(world.issues_saved) == 1
    assert alerts_in(capsys.readouterr().out) == []


def test_second_run_skips_everything(deps, world, connect):
    daily.run(deps)
    world.calls.clear()
    out = daily.run(deps)
    assert out.state == "done"
    assert [s["state"] for s in out.steps] == ["skipped", "skipped", "skipped", "skipped"]
    assert world.calls == [f"load:{AS_OF}", "plan:grades", "model:v5", "model:v4"]   # 数据和因子都没再调
    assert len(_records(connect, "data")) == 1 and len(_records(connect, "features")) == 1


def test_fmp_not_ready_waits_quietly_then_finishes(deps, world, connect, capsys):
    world.update_error = DataNotReady("11-19 的收盘数据要到 16:30 以后才取")
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("waiting", 0)
    assert [(s["name"], s["state"]) for s in out.steps] == [("data", "waiting")]
    assert world.calls == [f"update:{DATA_DAY}"]                                       # 后面的步骤没跑
    assert alerts_in(capsys.readouterr().out) == []                                    # 不告警
    [rec] = _records(connect, "data")
    assert (rec["status"], rec["error_kind"]) == ("failed", "data_not_ready")

    out = daily.run(deps)                                                              # 下一次触发
    assert out.state == "done"
    recs = _records(connect, "data")
    assert sorted((r["attempt"], r["status"]) for r in recs) == [(1, "failed"), (2, "succeeded")]


def test_blocking_check_stops_and_alerts(deps, world, connect, capsys):
    bad = type("C", (), {"name": "prices.coverage", "level": "block", "ok": False, "detail": "只有 61% 的证券有价格"})()
    found = [{"kind": "split_redated", "sid": 7, "detail": {"fmp_date": "2026-11-19", "date": "2026-11-20"}}]
    world.update_error = DataCheckFailed([bad], found)
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("failed", 1)
    assert world.calls == [f"update:{DATA_DAY}"]                                       # 因子、评级都没跑
    [alert] = alerts_in(capsys.readouterr().out)
    line = json.loads(alert)
    assert line["alert"] == "data_check_failed" and "只有 61% 的证券有价格" in line["message"]
    assert world.checks_saved == [(DATA_DAY, None, ["prices.coverage"])]              # 没提交，所以没有版本
    assert world.issues_saved == found                                                 # 没提交也记下发现的问题
    [rec] = _records(connect, "data")
    assert (rec["status"], rec["error_kind"]) == ("failed", "data_check_failed")
    daily.run(deps)                                                                   # 30 分钟后再触发：同一天不再告警
    assert alerts_in(capsys.readouterr().out) == []


def test_other_data_errors_are_recorded_without_alert(deps, world, connect, capsys):
    class FmpError(Exception):                     # 按类名认出 FmpError
        pass
    world.update_error = FmpError("HTTP 500")
    out = daily.run(deps)
    assert out.state == "failed" and alerts_in(capsys.readouterr().out) == []
    assert _records(connect, "data")[0]["error_kind"] == "fmp_error"
    world.update_error = RuntimeError("磁盘满了")
    daily.run(deps)
    assert _records(connect, "data")[0]["error_kind"] == "internal"


def test_features_failure_stops_before_grading(deps, world, connect):
    world.build_error = StoreConflict("别人刚提交了一个版本")
    out = daily.run(deps)
    assert out.state == "failed" and out.steps[-1]["name"] == "features"
    assert "plan:grades" not in world.calls
    [rec] = _records(connect, "features")
    assert (rec["status"], rec["error_kind"]) == ("failed", "internal") and "StoreConflict" in rec["error"]


def test_shadow_failure_does_not_fail_the_run(deps, world):
    world.results["v4"] = "failed"
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("done", 0)
    assert ("grades", AS_OF, "v5") in world.published


def test_primary_failure_fails_the_run(deps, world):
    world.results["v5"] = "failed"
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("failed", 1)
    assert world.calls[-1] == "model:v4"                                               # 影子照样跑了


def test_conflict_alerts_and_fails_for_primary(deps, world, capsys):
    world.results["v5"] = "conflict"
    out = daily.run(deps)
    assert out.state == "failed"
    [alert] = alerts_in(capsys.readouterr().out)
    assert json.loads(alert)["alert"] == "conflict" and "v5" in alert


def test_no_primary_model_fails(deps, world):
    world.roles["grades"] = [{"model_version": "v4", "role": "shadow"}]
    out = daily.run(deps)
    assert out.state == "failed"
    assert ("grades:plan", "failed") in [(s["name"], s["state"]) for s in out.steps]
    assert ("grades:v4", "published") in [(s["name"], s["state"]) for s in out.steps]  # 影子照样发布


def test_short_product_without_roles_fails_once_launched(deps, world):
    """短期信号 2026-11-25 对外（needs_primary）：这一天没有主模型就算失败，长期评级照常发布。"""
    out = daily.run(deps, products=["grades", "grades_short"])
    names = [(s["name"], s["state"]) for s in out.steps]
    assert out.state == "failed" and ("grades_short:plan", "failed") in names and ("grades:v5", "published") in names


def test_trial_product_without_roles_is_skipped(deps, world, monkeypatch):
    """还没上线的策略（不要求主模型）没有模型有角色：跳过，不算失败；长期评级照常。"""
    monkeypatch.setattr(daily, "PRODUCTS_WITH_PRIMARY", ("grades",))
    out = daily.run(deps, products=["grades", "grades_short"])
    names = [(s["name"], s["state"]) for s in out.steps]
    assert out.state == "done" and ("grades_short:plan", "skipped") in names and ("grades:v5", "published") in names


def test_trial_product_runs_with_only_a_shadow(deps, world, monkeypatch):
    """试跑阶段的策略只有影子、没有主模型：照样算、照样发布，失败了也不拖累整次运行。"""
    monkeypatch.setattr(daily, "PRODUCTS_WITH_PRIMARY", ("grades",))
    world.roles["grades_short"] = [{"model_version": "short_v1", "role": "shadow"}]
    out = daily.run(deps, products=["grades", "grades_short"])
    names = [(s["name"], s["state"]) for s in out.steps]
    assert out.state == "done" and ("grades_short:short_v1", "published") in names
    assert not [n for n, _ in names if n == "grades_short:plan"]
    assert ("grades_short", AS_OF, "short_v1") in world.published
    world.published.clear()
    world.results["short_v1"] = "failed"
    assert daily.run(deps, products=["grades", "grades_short"], force=True).state == "done"


def test_test_mode_runs_test_roles(deps, world):
    out = daily.run(deps, test=True, models=["v5"])
    assert out.state == "done"
    assert [s["name"] for s in out.steps[2:]] == ["grades:v5-test"]
    world.results["v4-test"] = "failed"
    assert daily.run(deps, test=True).state == "failed"                               # 测试角色失败也算失败


def test_only_one_pipeline_at_a_time(world, connect):
    """两个流水线同时跑（两个线程、同一个数据库）：后来的那个是 busy，什么都不做。"""
    world.update_gate = threading.Event()
    first: dict = {}
    t = threading.Thread(target=lambda: first.setdefault("out", daily.run(make_deps(world, connect))))
    t.start()
    try:
        assert world.entered.wait(10)
        second = daily.run(make_deps(world, connect))
        assert (second.state, second.steps, second.exit_code()) == ("busy", [], 0)
    finally:
        world.update_gate.set()
        t.join(10)
    assert first["out"].state == "done"
    assert world.calls.count(f"update:{DATA_DAY}") == 1


@pytest.mark.parametrize("now, as_of", [
    (datetime(2026, 11, 20, 18, 30, tzinfo=NY), date(2026, 11, 23)),   # 周五收盘后 → 下周一
    (datetime(2026, 11, 25, 19, 0, tzinfo=NY), date(2026, 11, 27)),    # 感恩节（11-26）前一天 → 假日后的第一个交易日
    (datetime(2026, 11, 24, 8, 0, tzinfo=NY), date(2026, 11, 24)),     # 交易日上午手动跑 → 今天
    (datetime(2026, 11, 22, 12, 0, tzinfo=NY), date(2026, 11, 23)),    # 周日 → 周一
])
def test_grading_day(world, connect, now, as_of):
    out = daily.run(make_deps(world, connect, now=now))
    assert out.as_of == as_of
    assert world.calls[0].startswith("update:") and world.calls[0] != f"update:{as_of}"   # 用前一个交易日的收盘


def test_backfill_a_past_day_skips_data(world, connect):
    world.through = date(2026, 12, 4)                                                  # 数据已经更新到最新
    out = daily.run(make_deps(world, connect), as_of=date(2026, 11, 23))
    assert out.as_of == date(2026, 11, 23) and out.state == "done"
    assert out.steps[0]["state"] == "skipped"
    assert world.calls[:2] == ["features:2026-11-23", "load:2026-11-23"]


def test_rejects_a_non_trading_day(deps):
    with pytest.raises(ValueError, match="不是交易日"):
        daily.run(deps, as_of=date(2026, 11, 26))


def test_outcome_json_is_one_line(deps):
    out = daily.run(deps)
    text = out.to_json()
    assert "\n" not in text
    body = json.loads(text)
    assert body["message"] == "jobs.daily.outcome" and body["state"] == "done" and body["as_of"] == "2026-11-20"
