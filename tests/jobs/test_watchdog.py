"""The deadline check (every live strategy has results/<id>/<grading day>.json) and the alert format."""
import json
import shutil
from datetime import date, datetime

import pytest
from pipeline_world import alerts_in

from quantlab.core import NY, runs
from quantlab.core.settings import Settings
from quantlab.jobs import alerts, watchdog
from quantlab.jobs.steps import real_deps
from quantlab.live import outputs

NOW = datetime(2026, 11, 19, 21, 30, tzinfo=NY)       # Thursday 21:30 -> every live strategy should have a result for Friday 11-20
AS_OF = date(2026, 11, 20)


def _run(conn, product, as_of, version):
    run_id, _ = runs.start(conn, product, as_of, version, "primary", code_version="test")
    return run_id


def test_written_means_no_problem(deps, world, capsys):
    world.written |= {("long_12m", AS_OF), ("short_7d", AS_OF)}
    assert watchdog.check(deps, NOW) == []
    assert alerts_in(capsys.readouterr().out) == []


def test_a_migration_not_run_is_a_problem(deps, world, connect, capsys):
    # migrations are run by hand (ql admin db migrate): the nightly check is the reminder when one was forgotten
    from quantlab.core import db
    world.written |= {("long_12m", AS_OF), ("short_7d", AS_OF)}
    last = db.migrations()[-1][0]
    with connect() as conn:
        conn.execute("delete from schema_migrations where version = %s", (last,))
    [problem] = watchdog.check(deps, NOW)
    assert problem.startswith("database migrations not run yet") and str(last) in problem and "ql admin db migrate" in problem


def test_missing_file_is_one_problem_and_one_alert(deps, world, connect, capsys):
    world.written.add(("short_7d", AS_OF))
    with connect() as conn:
        runs.fail(conn, _run(conn, "long_12m", AS_OF, "v5"), "model_error", "OutputError: emitted no insights")
    [problem] = watchdog.check(deps, NOW)
    assert problem.startswith("long_12m: no result for 2026-11-20") and "results/long_12m/2026-11-20.json" in problem
    assert "failed model_error" in problem and "no insights" in problem
    [alert] = alerts_in(capsys.readouterr().out)
    assert json.loads(alert)["alert"] == "deadline"


def test_never_started_points_at_the_stuck_upstream_step(deps, world, connect):
    world.written.add(("short_7d", AS_OF))
    with connect() as conn:
        runs.fail(conn, _run(conn, "data", date(2026, 11, 19), "-"), "data_not_ready", "FMP is not complete yet")
    [problem] = watchdog.check(deps, NOW)
    assert "stuck at the data update" in problem and "data_not_ready" in problem


def test_never_started_without_any_record(deps):
    problems = watchdog.check(deps, NOW)
    assert len(problems) == 2 and all("has not started yet" in p for p in problems)


def test_alert_line_format(capsys):
    alerts.fire("deadline", "long_12m: no result for 2026-11-20 yet")
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    line = json.loads(out)
    assert line == {"severity": "ERROR", "message": "QUANTLAB_ALERT deadline: long_12m: no result for 2026-11-20 yet",
                    "alert": "deadline"}


def test_unknown_alert_kind_is_a_bug():
    with pytest.raises(ValueError):
        alerts.fire("something", "x")


def test_real_has_result_finds_a_file_only_in_the_master_on_a_fresh_instance(store, tmp_path):
    """A fresh Cloud Run instance: the data directory is empty and the watchdog is its first request (no open_store before it).
    The result file is only in the master; it must still be found (false deadline alerts on 2026-12-05 and 12-08)."""
    origin = tmp_path / "origin"
    shutil.copytree(store.root, origin)
    rel = outputs.path("long_12m", AS_OF)
    (origin / rel).parent.mkdir(parents=True)
    (origin / rel).write_text("{}")
    s = Settings(data_root=tmp_path / "cache", data_origin=str(origin), database_url="postgresql://unused", code_version="t")
    strategy = next(x for x in outputs.output_strategies() if x.id == "long_12m")

    has_result = real_deps(s).has_result
    assert has_result(strategy, AS_OF)
    assert not has_result(strategy, date(2026, 11, 23))
