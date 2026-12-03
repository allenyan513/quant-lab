"""The daily pipeline: order, idempotence, waiting for data, failed checks, a strategy failing, mutual exclusion, grading day, backfill."""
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
    assert world.calls == [f"update:{DATA_DAY}", f"features:{AS_OF}", "results:long_12m", "results:short_7d"]
    assert [(s["name"], s["state"]) for s in out.steps] == [
        ("data", "done"), ("features", "done"), ("results:long_12m", "done"), ("results:short_7d", "done")]
    assert "FMP 42 calls" in out.steps[0]["detail"] and out.steps[0]["fmp_calls"] == 42
    # run records: one each for data and features, both succeeded, with code version, data version and execution name recorded
    [data] = _records(connect, "data")
    assert (data["as_of"], data["model_version"], data["status"], data["data_version"]) == (
        DATA_DAY, "-", "succeeded", f"v-data-{DATA_DAY}")
    assert (data["code_version"], data["execution"], data["data_through"]) == ("test", None, DATA_DAY)
    [feat] = _records(connect, "features")
    assert (feat["as_of"], feat["status"], feat["data_version"]) == (AS_OF, "succeeded", f"v-features-{AS_OF}")
    # one run record per strategy: product = strategy id, model_version = its version
    [long] = _records(connect, "long_12m")
    assert (long["as_of"], long["model_version"], long["status"], long["data_version"]) == (
        AS_OF, "v5", "succeeded", f"v-features-{AS_OF}")
    # check results and issues to review were handed to the persistence functions of data.quality
    assert world.checks_saved == [(DATA_DAY, f"v-data-{DATA_DAY}", ["prices.coverage", "cap.suspects"])]
    assert len(world.issues_saved) == 1
    assert alerts_in(capsys.readouterr().out) == []


def test_second_run_skips_everything(deps, world, connect):
    daily.run(deps)
    world.calls.clear()
    out = daily.run(deps)
    assert out.state == "done"
    assert [s["state"] for s in out.steps] == ["skipped"] * 4
    assert world.calls == []                                                 # nothing was called again
    assert len(_records(connect, "data")) == 1 and len(_records(connect, "features")) == 1
    assert len(_records(connect, "long_12m")) == 1                           # a written day gets no new run record


def test_fmp_not_ready_waits_quietly_then_finishes(deps, world, connect, capsys):
    world.update_error = DataNotReady("the 11-19 close data is not fetched until after 16:30")
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("waiting", 0)
    assert [(s["name"], s["state"]) for s in out.steps] == [("data", "waiting")]
    assert world.calls == [f"update:{DATA_DAY}"]                                       # the later steps did not run
    assert alerts_in(capsys.readouterr().out) == []                                    # no alert
    [rec] = _records(connect, "data")
    assert (rec["status"], rec["error_kind"]) == ("failed", "data_not_ready")

    out = daily.run(deps)                                                              # the next trigger
    assert out.state == "done"
    recs = _records(connect, "data")
    assert sorted((r["attempt"], r["status"]) for r in recs) == [(1, "failed"), (2, "succeeded")]


def test_blocking_check_stops_and_alerts(deps, world, connect, capsys):
    bad = type("C", (), {"name": "prices.coverage", "level": "block", "ok": False, "detail": "only 61% of securities have prices"})()
    found = [{"kind": "split_redated", "sid": 7, "detail": {"fmp_date": "2026-11-19", "date": "2026-11-20"}}]
    world.update_error = DataCheckFailed([bad], found)
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("failed", 1)
    assert world.calls == [f"update:{DATA_DAY}"]                                       # neither features nor results ran
    [alert] = alerts_in(capsys.readouterr().out)
    line = json.loads(alert)
    assert line["alert"] == "data_check_failed" and "only 61% of securities have prices" in line["message"]
    assert world.checks_saved == [(DATA_DAY, None, ["prices.coverage"])]              # not committed, so no version
    assert world.issues_saved == found                                                 # the issues found are recorded even though nothing was committed
    [rec] = _records(connect, "data")
    assert (rec["status"], rec["error_kind"]) == ("failed", "data_check_failed")
    daily.run(deps)                                                                   # triggered again 30 minutes later: no second alert the same day
    assert alerts_in(capsys.readouterr().out) == []


def test_other_data_errors_are_recorded_without_alert(deps, world, connect, capsys):
    class FmpError(Exception):                     # recognized by class name as FmpError
        pass
    world.update_error = FmpError("HTTP 500")
    out = daily.run(deps)
    assert out.state == "failed" and alerts_in(capsys.readouterr().out) == []
    assert _records(connect, "data")[0]["error_kind"] == "fmp_error"
    world.update_error = RuntimeError("disk full")
    daily.run(deps)
    assert _records(connect, "data")[0]["error_kind"] == "internal"


def test_features_failure_stops_before_results(deps, world, connect):
    world.build_error = StoreConflict("someone just committed a version")
    out = daily.run(deps)
    assert out.state == "failed" and out.steps[-1]["name"] == "features"
    assert not any(c.startswith("results:") for c in world.calls)
    [rec] = _records(connect, "features")
    assert (rec["status"], rec["error_kind"]) == ("failed", "internal") and "StoreConflict" in rec["error"]


def test_a_failing_strategy_fails_the_run_but_not_the_others(deps, world, connect, capsys):
    """One strategy failing: this run is failed (the next trigger retries), the other strategy writes its file, and no alert (the watchdog alerts at the deadline)."""
    from quantlab.live import outputs
    world.broken["long_12m"] = outputs.OutputError("long_12m 2026-11-20 emitted no insights")
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("failed", 1)
    assert [(s["name"], s["state"]) for s in out.steps][-2:] == [("results:long_12m", "failed"), ("results:short_7d", "done")]
    assert alerts_in(capsys.readouterr().out) == []
    [rec] = _records(connect, "long_12m")
    assert (rec["status"], rec["error_kind"]) == ("failed", "model_error") and "no insights" in rec["error"]
    world.broken["long_12m"] = RuntimeError("bug")
    daily.run(deps)
    assert _records(connect, "long_12m")[0]["error_kind"] == "internal"
    del world.broken["long_12m"]
    assert daily.run(deps).state == "done"                                     # retried on the next trigger
    assert sorted(r["status"] for r in _records(connect, "long_12m")) == ["failed", "failed", "succeeded"]


def test_no_output_strategies_is_done(deps, world):
    world.strategies = []
    out = daily.run(deps)
    assert out.state == "done" and [s["name"] for s in out.steps] == ["data", "features"]


def test_only_one_pipeline_at_a_time(world, connect):
    """Two pipelines running at once (two threads, same database): the later one is busy and does nothing."""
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


def test_records_left_running_by_a_dead_run_are_closed(deps, world, connect, capsys):
    """A run that died (instance stopped) left its record running. The next run holds the lock, so it closes it as failed."""
    with connect() as conn:
        dead, _ = runs.start(conn, "data", DATA_DAY, "-", "primary", code_version="old")
    out = daily.run(deps)
    assert out.state == "done"
    with connect() as conn:
        got = conn.execute("select status, error_kind, error, finished_at from job_runs where run_id = %s", (dead,)).fetchone()
        assert conn.execute("select count(*) as n from job_runs where status = 'running'").fetchone()["n"] == 0
    assert (got["status"], got["error_kind"], got["finished_at"]) == ("failed", "internal", None)
    assert got["error"].startswith("abandoned")
    assert "jobs.daily.abandoned" in capsys.readouterr().out


def test_a_busy_run_leaves_running_records_alone(world, connect):
    """Only the lock holder may close records: a run that finds the lock taken must not touch the live run's record."""
    world.update_gate = threading.Event()
    t = threading.Thread(target=lambda: daily.run(make_deps(world, connect)))
    t.start()
    try:
        assert world.entered.wait(10)
        assert daily.run(make_deps(world, connect)).state == "busy"
        with connect() as conn:
            [live] = runs.search(conn, "data")
        assert live["status"] == "running"
    finally:
        world.update_gate.set()
        t.join(10)


@pytest.mark.parametrize("now, as_of", [
    (datetime(2026, 11, 20, 18, 30, tzinfo=NY), date(2026, 11, 23)),   # after Friday's close -> next Monday
    (datetime(2026, 11, 25, 19, 0, tzinfo=NY), date(2026, 11, 27)),    # the day before Thanksgiving (11-26) -> the first trading day after the holiday
    (datetime(2026, 11, 24, 8, 0, tzinfo=NY), date(2026, 11, 24)),     # manual run on a trading-day morning -> today
    (datetime(2026, 11, 22, 12, 0, tzinfo=NY), date(2026, 11, 23)),    # Sunday -> Monday
])
def test_grading_day(world, connect, now, as_of):
    out = daily.run(make_deps(world, connect, now=now))
    assert out.as_of == as_of
    assert world.calls[0].startswith("update:") and world.calls[0] != f"update:{as_of}"   # uses the previous trading day's close


def test_backfill_a_past_day_skips_data(world, connect):
    world.through = date(2026, 12, 4)                                                  # the data is already updated to the latest
    out = daily.run(make_deps(world, connect), as_of=date(2026, 11, 23))
    assert out.as_of == date(2026, 11, 23) and out.state == "done"
    assert out.steps[0]["state"] == "skipped"
    assert world.calls[:2] == ["features:2026-11-23", "results:long_12m"]


def test_rejects_a_non_trading_day(deps):
    with pytest.raises(ValueError, match="not a trading day"):
        daily.run(deps, as_of=date(2026, 11, 26))


def test_outcome_json_is_one_line(deps):
    out = daily.run(deps)
    text = out.to_json()
    assert "\n" not in text
    body = json.loads(text)
    assert body["message"] == "jobs.daily.outcome" and body["state"] == "done" and body["as_of"] == "2026-11-20"


def test_paper_runs_after_the_results_and_once_per_night(world, connect):
    world.paper_off = ["old_one"]
    deps = make_deps(world, connect, paper=True)
    out = daily.run(deps)
    assert out.state == "done" and world.calls[-1] == "paper:daily_spy"
    assert [(s["name"], s["state"]) for s in out.steps][-2:] == [("paper:off", "done"), ("paper:daily_spy", "done")]
    assert "old_one" in out.steps[-2]["detail"]
    [rec] = _records(connect, "paper:daily_spy")
    assert (rec["as_of"], rec["status"]) == (AS_OF, "succeeded")
    world.calls.clear()
    out = daily.run(deps)                                                      # the next trigger: nothing left to do
    assert out.steps[-1]["state"] == "skipped" and world.calls == [] and len(_records(connect, "paper:daily_spy")) == 1


def test_a_failing_paper_strategy_fails_the_run(world, connect):
    from quantlab.live import paper
    world.paper_broken["daily_spy"] = paper.PaperError("daily_spy replay failed: ZeroDivisionError")
    out = daily.run(make_deps(world, connect, paper=True))
    assert out.state == "failed" and out.steps[-1]["name"] == "paper:daily_spy"
    assert ("results:long_12m", "done") in [(s["name"], s["state"]) for s in out.steps]   # the results were still written
    [rec] = _records(connect, "paper:daily_spy")
    assert (rec["status"], rec["error_kind"]) == ("failed", "model_error")


def test_a_backfill_leaves_paper_alone(world, connect):
    world.through = date(2026, 12, 4)
    out = daily.run(make_deps(world, connect, paper=True), as_of=date(2026, 11, 23))
    assert out.state == "done" and not any(c.startswith("paper:") for c in world.calls)
