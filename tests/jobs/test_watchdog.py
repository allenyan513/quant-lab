"""截止检查和告警的格式。"""
import json
from datetime import date, datetime

import pytest
from pipeline_world import alerts_in

from quantlab.core import NY, runs
from quantlab.jobs import alerts
from quantlab.sweetvaluelab import watchdog

NOW = datetime(2026, 11, 19, 21, 30, tzinfo=NY)       # 周四 21:30 → 该有周五 11-20 的评级
AS_OF = date(2026, 11, 20)


@pytest.fixture
def only_long(monkeypatch):
    """下面多数用例只看长期评级的截止：短期（2026-11-25 起也要按时发布）在最后两个用例里单独测。"""
    monkeypatch.setattr(watchdog, "PRODUCTS_WITH_PRIMARY", ("grades",))


def _run(conn, product, as_of, version, role="primary"):
    run_id, _ = runs.start(conn, product, as_of, version, role, code_version="test")
    return run_id


def test_published_means_no_problem(only_long, deps, connect, capsys):
    with connect() as conn:
        runs.publish(conn, _run(conn, "grades", AS_OF, "v5"), '{"as_of": "2026-11-20"}')
    assert watchdog.check(deps, NOW) == []
    assert alerts_in(capsys.readouterr().out) == []


def test_not_published_is_one_problem_and_one_alert(only_long, deps, connect, capsys):
    with connect() as conn:
        runs.finish(conn, _run(conn, "grades", AS_OF, "v5"), "failed", "validate_failed", "股票池只有 900 只")
        runs.publish(conn, _run(conn, "grades", AS_OF, "v4", "shadow"), '{}')       # 补的历史发布了不算数
    [problem] = watchdog.check(deps, NOW)
    assert "v5 还没发布" in problem and "validate_failed" in problem and "900" in problem
    [alert] = alerts_in(capsys.readouterr().out)
    assert json.loads(alert)["alert"] == "deadline"


def test_never_started_points_at_the_stuck_upstream_step(only_long, deps, connect):
    with connect() as conn:
        runs.finish(conn, _run(conn, "data", date(2026, 11, 19), "-"), "failed", "data_not_ready", "FMP 还没到齐")
    [problem] = watchdog.check(deps, NOW)
    assert "卡在数据更新" in problem and "data_not_ready" in problem


def test_never_started_without_any_record(deps, only_long):
    [problem] = watchdog.check(deps, NOW)
    assert "还没开始跑" in problem


def test_no_current_version_is_a_problem(only_long, deps, world, capsys):
    world.roles["grades"] = []
    [problem] = watchdog.check(deps, NOW)
    assert "没有当前版本" in problem
    assert len(alerts_in(capsys.readouterr().out)) == 1


def test_alert_line_format(capsys):
    alerts.fire("deadline", "grades：2026-11-20 的当前版本 v5 还没发布")
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    line = json.loads(out)
    assert line == {"severity": "ERROR", "message": "QUANTLAB_ALERT deadline: grades：2026-11-20 的当前版本 v5 还没发布",
                    "alert": "deadline"}


def test_unknown_alert_kind_is_a_bug():
    with pytest.raises(ValueError):
        alerts.fire("something", "x")


def test_every_product_with_a_primary_is_checked(deps, world, connect):
    """短期信号 2026-11-25 对外：有当前版本而没发布要报，没有当前版本也要报。"""
    world.roles["grades_short"] = [{"model_version": "short_v1", "role": "primary"}]
    with connect() as conn:
        runs.publish(conn, _run(conn, "grades", AS_OF, "v5"), '{}')
    [problem] = watchdog.check(deps, NOW)
    assert problem.startswith("grades_short：") and "short_v1 还没发布" in problem
    world.roles["grades_short"] = []
    [problem] = watchdog.check(deps, NOW)
    assert problem.startswith("grades_short：") and "没有当前版本" in problem


def test_trial_product_without_a_primary_is_not_checked(deps, world, connect, monkeypatch):
    """试跑中的策略（不要求按时发布）：没有当前版本不报。"""
    monkeypatch.setattr(watchdog, "PRODUCTS_WITH_PRIMARY", ("grades",))
    world.roles["grades_short"] = []
    with connect() as conn:
        runs.publish(conn, _run(conn, "grades", AS_OF, "v5"), '{}')
    assert watchdog.check(deps, NOW) == []
