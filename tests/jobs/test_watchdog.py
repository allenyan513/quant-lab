"""The deadline check and the alert format."""
import json
from datetime import date, datetime

import pytest
from pipeline_world import alerts_in

from quantlab.core import NY, runs
from quantlab.jobs import alerts
from quantlab.sweetvaluelab import watchdog

NOW = datetime(2026, 11, 19, 21, 30, tzinfo=NY)       # Thursday 21:30 -> there should be a grade for Friday 11-20
AS_OF = date(2026, 11, 20)


@pytest.fixture
def only_long(monkeypatch):
    """Most cases below only look at the long-term grade deadline: the short-term one (also required to publish on time since 2026-11-25) is tested separately in the last two cases."""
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
        runs.finish(conn, _run(conn, "grades", AS_OF, "v5"), "failed", "validate_failed", "universe has only 900 stocks")
        runs.publish(conn, _run(conn, "grades", AS_OF, "v4", "shadow"), '{}')       # a backfilled historical publish does not count
    [problem] = watchdog.check(deps, NOW)
    assert "v5 of 2026-11-20 is not published yet" in problem and "validate_failed" in problem and "900" in problem
    [alert] = alerts_in(capsys.readouterr().out)
    assert json.loads(alert)["alert"] == "deadline"


def test_never_started_points_at_the_stuck_upstream_step(only_long, deps, connect):
    with connect() as conn:
        runs.finish(conn, _run(conn, "data", date(2026, 11, 19), "-"), "failed", "data_not_ready", "FMP is not complete yet")
    [problem] = watchdog.check(deps, NOW)
    assert "stuck at the data update" in problem and "data_not_ready" in problem


def test_never_started_without_any_record(deps, only_long):
    [problem] = watchdog.check(deps, NOW)
    assert "has not started yet" in problem


def test_no_current_version_is_a_problem(only_long, deps, world, capsys):
    world.roles["grades"] = []
    [problem] = watchdog.check(deps, NOW)
    assert "no current version" in problem
    assert len(alerts_in(capsys.readouterr().out)) == 1


def test_alert_line_format(capsys):
    alerts.fire("deadline", "grades: the current version v5 of 2026-11-20 is not published yet")
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    line = json.loads(out)
    assert line == {"severity": "ERROR", "message": "QUANTLAB_ALERT deadline: grades: the current version v5 of 2026-11-20 is not published yet",
                    "alert": "deadline"}


def test_unknown_alert_kind_is_a_bug():
    with pytest.raises(ValueError):
        alerts.fire("something", "x")


def test_every_product_with_a_primary_is_checked(deps, world, connect):
    """The short-term signal went public on 2026-11-25: report a current version that is not published, and also report a missing current version."""
    world.roles["grades_short"] = [{"model_version": "short_v1", "role": "primary"}]
    with connect() as conn:
        runs.publish(conn, _run(conn, "grades", AS_OF, "v5"), '{}')
    [problem] = watchdog.check(deps, NOW)
    assert problem.startswith("grades_short: ") and "short_v1 of 2026-11-20 is not published yet" in problem
    world.roles["grades_short"] = []
    [problem] = watchdog.check(deps, NOW)
    assert problem.startswith("grades_short: ") and "no current version" in problem


def test_trial_product_without_a_primary_is_not_checked(deps, world, connect, monkeypatch):
    """A strategy on trial (not required to publish on time): no current version is not reported."""
    monkeypatch.setattr(watchdog, "PRODUCTS_WITH_PRIMARY", ("grades",))
    world.roles["grades_short"] = []
    with connect() as conn:
        runs.publish(conn, _run(conn, "grades", AS_OF, "v5"), '{}')
    assert watchdog.check(deps, NOW) == []
