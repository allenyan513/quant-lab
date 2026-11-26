"""The daily pipeline: order, idempotence, waiting for data, failed checks, model failure, mutual exclusion, rating day, backfill."""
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
                           "model:v5"]                                              # the current version
    assert [(s["name"], s["state"]) for s in out.steps] == [
        ("data", "done"), ("features", "done"), ("grades:v5", "published")]
    assert "FMP 42 calls" in out.steps[0]["detail"] and out.steps[0]["fmp_calls"] == 42
    # run records: one each for data and features, both succeeded, with code version, data version and execution name recorded
    [data] = _records(connect, "data")
    assert (data["as_of"], data["model_version"], data["status"], data["data_version"]) == (
        DATA_DAY, "-", "succeeded", f"v-data-{DATA_DAY}")
    assert (data["code_version"], data["execution"], data["data_through"]) == ("test", "exec-1", DATA_DAY)
    [feat] = _records(connect, "features")
    assert (feat["as_of"], feat["status"], feat["data_version"]) == (AS_OF, "succeeded", f"v-features-{AS_OF}")
    # check results and issues to review were handed to the persistence functions of data.quality
    assert world.checks_saved == [(DATA_DAY, f"v-data-{DATA_DAY}", ["prices.coverage", "cap.suspects"])]
    assert len(world.issues_saved) == 1
    assert alerts_in(capsys.readouterr().out) == []


def test_second_run_skips_everything(deps, world, connect):
    daily.run(deps)
    world.calls.clear()
    out = daily.run(deps)
    assert out.state == "done"
    assert [s["state"] for s in out.steps] == ["skipped", "skipped", "skipped"]
    assert world.calls == [f"load:{AS_OF}", "plan:grades", "model:v5"]   # data and features were not called again
    assert len(_records(connect, "data")) == 1 and len(_records(connect, "features")) == 1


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
    assert world.calls == [f"update:{DATA_DAY}"]                                       # neither features nor grades ran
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


def test_features_failure_stops_before_grading(deps, world, connect):
    world.build_error = StoreConflict("someone just committed a version")
    out = daily.run(deps)
    assert out.state == "failed" and out.steps[-1]["name"] == "features"
    assert "plan:grades" not in world.calls
    [rec] = _records(connect, "features")
    assert (rec["status"], rec["error_kind"]) == ("failed", "internal") and "StoreConflict" in rec["error"]


def test_primary_failure_fails_the_run(deps, world):
    world.results["v5"] = "failed"
    out = daily.run(deps)
    assert (out.state, out.exit_code()) == ("failed", 1)


def test_conflict_alerts_and_fails_for_primary(deps, world, capsys):
    world.results["v5"] = "conflict"
    out = daily.run(deps)
    assert out.state == "failed"
    [alert] = alerts_in(capsys.readouterr().out)
    assert json.loads(alert)["alert"] == "conflict" and "v5" in alert


def test_no_current_version_fails(deps, world):
    world.roles["grades"] = []
    out = daily.run(deps)
    assert out.state == "failed"
    assert ("grades:plan", "failed") in [(s["name"], s["state"]) for s in out.steps]


def test_short_product_without_roles_fails_once_launched(deps, world):
    """The short-term signal went public on 2026-11-25 (needs_primary): no current version on this day counts as failure, and the long-term grades publish as usual."""
    out = daily.run(deps, products=["grades", "grades_short"])
    names = [(s["name"], s["state"]) for s in out.steps]
    assert out.state == "failed" and ("grades_short:plan", "failed") in names and ("grades:v5", "published") in names


def test_trial_product_without_roles_is_skipped(deps, world, monkeypatch):
    """A strategy not live yet (not required to publish on time) that has never published a version: skipped, not a failure; long-term grades as usual."""
    monkeypatch.setattr(daily, "PRODUCTS_WITH_PRIMARY", ("grades",))
    out = daily.run(deps, products=["grades", "grades_short"])
    names = [(s["name"], s["state"]) for s in out.steps]
    assert out.state == "done" and ("grades_short:plan", "skipped") in names and ("grades:v5", "published") in names


def test_test_mode_runs_test_roles(deps, world):
    out = daily.run(deps, test=True, models=["v5"])
    assert out.state == "done"
    assert [s["name"] for s in out.steps[2:]] == ["grades:v5-test"]
    world.results["v5-test"] = "failed"
    assert daily.run(deps, test=True, force=True).state == "failed"                               # a failing test role also counts as failure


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
    assert world.calls[:2] == ["features:2026-11-23", "load:2026-11-23"]


def test_rejects_a_non_trading_day(deps):
    with pytest.raises(ValueError, match="not a trading day"):
        daily.run(deps, as_of=date(2026, 11, 26))


def test_outcome_json_is_one_line(deps):
    out = daily.run(deps)
    text = out.to_json()
    assert "\n" not in text
    body = json.loads(text)
    assert body["message"] == "jobs.daily.outcome" and body["state"] == "done" and body["as_of"] == "2026-11-20"


def test_daily_results_run_before_grading_and_one_failure_does_not_stop_the_rest(deps, world):
    """Daily results: every live strategy runs this day; if one fails this run counts as failed (retried on the next trigger), and the other strategies and the later grading go on as usual."""
    from dataclasses import replace
    from types import SimpleNamespace

    def produce(store, strategy, as_of):
        world.calls.append(f"results:{strategy.id}")
        if strategy.id == "bad":
            raise RuntimeError("algorithm broken")
        return "done", f"results/{strategy.id}/{as_of}.json"
    d = replace(deps, live_strategies=lambda: [SimpleNamespace(id="bad"), SimpleNamespace(id="good")],
                produce=produce)
    out = daily.run(d)
    assert out.state == "failed"
    assert [(s["name"], s["state"]) for s in out.steps] == [
        ("data", "done"), ("features", "done"), ("results:bad", "failed"), ("results:good", "done"),
        ("grades:v5", "published")]
    assert world.calls.index("results:good") < world.calls.index("plan:grades")
    assert daily.run(replace(d, live_strategies=lambda: [SimpleNamespace(id="good")])).state == "done"
    test = daily.run(d, test=True)                                     # trial version: no daily results
    assert not any(s["name"].startswith("results") for s in test.steps)
