"""The daily pipeline: order, idempotence, waiting for data, failed checks, a strategy failing, mutual exclusion, grading day, backfill."""
import json
import threading
from datetime import date, datetime

import pytest
from pipeline_world import AS_OF, DATA_DAY, alerts_in, make_deps

from quantlab.core import NY
from quantlab.core.errors import DataCheckFailed, DataNotReady, StoreConflict
from quantlab.jobs import daily
from quantlab.jobs.runs import RunBook


def _records(settings, product):
    """Every run record of product, newest first, with the days as dates."""
    rows = [r for f in sorted((settings.data_root / "jobs" / "runs").glob("*.json")) for r in json.loads(f.read_text())
            if r["product"] == product]
    for r in rows:
        r["as_of"] = date.fromisoformat(r["as_of"])
        r["data_through"] = r["data_through"] and date.fromisoformat(r["data_through"])
    return sorted(rows, key=lambda r: (r["started_at"], r["attempt"]), reverse=True)


def test_runs_every_step_in_order(deps, world, settings, capsys):
    out = daily.run(deps)
    assert (out.as_of, out.data_day, out.state, out.exit_code()) == (AS_OF, DATA_DAY, "done", 0)
    assert world.calls == [f"update:{DATA_DAY}", f"features:{AS_OF}", "results:long_12m", "results:short_7d"]
    assert [(s["name"], s["state"]) for s in out.steps] == [
        ("data", "done"), ("features", "done"), ("results:long_12m", "done"), ("results:short_7d", "done")]
    assert "FMP 42 calls" in out.steps[0]["detail"] and out.steps[0]["fmp_calls"] == 42
    # run records: one each for data and features, both succeeded, with code version, data version and execution name recorded
    [data] = _records(settings, "data")
    assert (data["as_of"], data["model_version"], data["status"], data["data_version"]) == (
        DATA_DAY, "-", "succeeded", f"v-data-{DATA_DAY}")
    assert (data["code_version"], data["data_through"]) == ("test", DATA_DAY)
    [feat] = _records(settings, "features")
    assert (feat["as_of"], feat["status"], feat["data_version"]) == (AS_OF, "succeeded", f"v-features-{AS_OF}")
    # one run record per strategy: product = strategy id, model_version = its version
    [long] = _records(settings, "long_12m")
    assert (long["as_of"], long["model_version"], long["status"], long["data_version"]) == (
        AS_OF, "v5", "succeeded", f"v-features-{AS_OF}")
    # check results and issues to review were handed to the persistence functions of data.quality
    assert world.checks_saved == [(DATA_DAY, f"v-data-{DATA_DAY}", ["prices.coverage", "cap.suspects"])]
    assert len(world.issues_saved) == 1
    assert alerts_in(capsys.readouterr().out) == []


def test_second_run_skips_everything(deps, world, settings):
    daily.run(deps)
    world.calls.clear()
    out = daily.run(deps)
    assert out.state == "done"
    assert [s["state"] for s in out.steps] == ["skipped"] * 4
    assert world.calls == []                                                 # nothing was called again
    assert len(_records(settings, "data")) == 1 and len(_records(settings, "features")) == 1
    assert len(_records(settings, "long_12m")) == 1                           # a written day gets no new run record


def test_fmp_not_ready_waits_quietly_then_finishes(deps, world, settings, capsys):
    world.update_error = DataNotReady("the 11-19 close data is not fetched until after 16:30")
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("waiting", 0)
    assert [(s["name"], s["state"]) for s in out.steps] == [("data", "waiting")]
    assert world.calls == [f"update:{DATA_DAY}"]                                       # the later steps did not run
    assert alerts_in(capsys.readouterr().out) == []                                    # no alert
    [rec] = _records(settings, "data")
    assert (rec["status"], rec["error_kind"]) == ("failed", "data_not_ready")

    out = daily.run(deps)                                                              # the next trigger
    assert out.state == "done"
    recs = _records(settings, "data")
    assert sorted((r["attempt"], r["status"]) for r in recs) == [(1, "failed"), (2, "succeeded")]


def test_blocking_check_stops_and_alerts(deps, world, settings, capsys):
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
    [rec] = _records(settings, "data")
    assert (rec["status"], rec["error_kind"]) == ("failed", "data_check_failed")
    daily.run(deps)                                                                   # triggered again 30 minutes later: no second alert the same day
    assert alerts_in(capsys.readouterr().out) == []


def test_other_data_errors_are_recorded_without_alert(deps, world, settings, capsys):
    class FmpError(Exception):                     # recognized by class name as FmpError
        pass
    world.update_error = FmpError("HTTP 500")
    out = daily.run(deps)
    assert out.state == "failed" and alerts_in(capsys.readouterr().out) == []
    assert _records(settings, "data")[0]["error_kind"] == "fmp_error"
    world.update_error = RuntimeError("disk full")
    daily.run(deps)
    assert _records(settings, "data")[0]["error_kind"] == "internal"


def test_features_failure_stops_before_results(deps, world, settings):
    world.build_error = StoreConflict("someone just committed a version")
    out = daily.run(deps)
    assert out.state == "failed" and out.steps[-1]["name"] == "features"
    assert not any(c.startswith("results:") for c in world.calls)
    [rec] = _records(settings, "features")
    assert (rec["status"], rec["error_kind"]) == ("failed", "internal") and "StoreConflict" in rec["error"]


def test_a_failing_strategy_fails_the_run_but_not_the_others(deps, world, settings, capsys):
    """One strategy failing: this run is failed (the next trigger retries), the other strategy writes its file, and no alert (the watchdog alerts at the deadline)."""
    from quantlab.live import outputs
    world.broken["long_12m"] = outputs.OutputError("long_12m 2026-11-20 emitted no insights")
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("failed", 1)
    assert [(s["name"], s["state"]) for s in out.steps][-2:] == [("results:long_12m", "failed"), ("results:short_7d", "done")]
    assert alerts_in(capsys.readouterr().out) == []
    [rec] = _records(settings, "long_12m")
    assert (rec["status"], rec["error_kind"]) == ("failed", "model_error") and "no insights" in rec["error"]
    world.broken["long_12m"] = RuntimeError("bug")
    daily.run(deps)
    assert _records(settings, "long_12m")[0]["error_kind"] == "internal"
    del world.broken["long_12m"]
    assert daily.run(deps).state == "done"                                     # retried on the next trigger
    assert sorted(r["status"] for r in _records(settings, "long_12m")) == ["failed", "failed", "succeeded"]


def test_no_output_strategies_is_done(deps, world):
    world.strategies = []
    out = daily.run(deps)
    assert out.state == "done" and [s["name"] for s in out.steps] == ["data", "features"]


def test_only_one_pipeline_at_a_time(world, settings):
    """Two pipelines running at once (two threads, same data directory): the later one is busy and does nothing."""
    world.update_gate = threading.Event()
    first: dict = {}
    t = threading.Thread(target=lambda: first.setdefault("out", daily.run(make_deps(world, settings))))
    t.start()
    try:
        assert world.entered.wait(10)
        second = daily.run(make_deps(world, settings))
        assert (second.state, second.steps, second.exit_code()) == ("busy", [], 0)
    finally:
        world.update_gate.set()
        t.join(10)
    assert first["out"].state == "done"
    assert world.calls.count(f"update:{DATA_DAY}") == 1


def test_records_left_running_by_a_dead_run_are_closed(deps, world, settings, capsys):
    """A run that died (instance stopped) left its record running. The next run holds the lock, so it closes it as failed."""
    dead, _ = RunBook(settings).start("data", DATA_DAY, "-", code_version="old")
    out = daily.run(deps)
    assert out.state == "done"
    rows = _records(settings, "data")
    [got] = [r for r in rows if r["run_id"] == dead]
    assert not any(r["status"] == "running" for r in rows)
    assert (got["status"], got["error_kind"], got["finished_at"]) == ("failed", "internal", None)
    assert got["error"].startswith("abandoned")
    assert "jobs.daily.abandoned" in capsys.readouterr().out


def test_a_busy_run_leaves_running_records_alone(world, settings):
    """Only the lock holder may close records: a run that finds the lock taken must not touch the live run's record."""
    world.update_gate = threading.Event()
    t = threading.Thread(target=lambda: daily.run(make_deps(world, settings)))
    t.start()
    try:
        assert world.entered.wait(10)
        assert daily.run(make_deps(world, settings)).state == "busy"
        [live] = _records(settings, "data")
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
def test_grading_day(world, settings, now, as_of):
    out = daily.run(make_deps(world, settings, now=now))
    assert out.as_of == as_of
    assert world.calls[0].startswith("update:") and world.calls[0] != f"update:{as_of}"   # uses the previous trading day's close


def test_backfill_a_past_day_skips_data(world, settings):
    world.through = date(2026, 12, 4)                                                  # the data is already updated to the latest
    out = daily.run(make_deps(world, settings), as_of=date(2026, 11, 23))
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

