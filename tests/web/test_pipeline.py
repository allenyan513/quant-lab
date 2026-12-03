"""System > Pipeline (GET /api/pipeline, quantlab/api/internal/pipeline.py): the night's expected calls against the recorded ones."""
import json
import uuid
from datetime import date, datetime, timedelta

from quantlab.api.internal import pipeline
from quantlab.core import NY, runs

MON = date(2026, 12, 7)


def at(day, hh, mm=0):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=NY)


def _call(conn, task, t, state, source="scheduler", steps=None, problems=None, status=200, seconds=0.3):
    detail = {"problems": problems} if task == "watchdog" else {"steps": steps or []}
    conn.execute("insert into task_calls (call_id, task, source, called_at, state, http_status, finished_at, detail) "
                 "values (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
                 (uuid.uuid4(), task, source, t, state, status, t + timedelta(seconds=seconds), json.dumps(detail)))


def test_default_night_and_night_of():
    assert pipeline.default_night(at(MON, 21, 40)) == MON
    assert pipeline.default_night(at(MON, 9)) == date(2026, 12, 4)                # Monday morning: Friday night
    assert pipeline.default_night(at(date(2026, 12, 6), 20)) == date(2026, 12, 4)  # Sunday
    assert pipeline.night_of(at(date(2026, 12, 8), 2)) == MON                      # after midnight: still Monday's night
    assert pipeline.night_of(at(date(2026, 12, 8), 11)) == MON                     # a manual call the next morning: Monday's work again
    assert pipeline.night_of(at(MON, 16)) == MON                                    # from the close on: that day's night
    assert pipeline.night_of(at(date(2026, 12, 5), 12)) == date(2026, 12, 4)        # Saturday: Friday's night
    assert pipeline.night_of(at(MON, 10)) == date(2026, 12, 4)                     # Monday morning: Friday's night


def test_the_night_calls_began_is_unrecorded_not_missed():
    """Calls were first kept at 11:00 the next morning (a manual call, 2026-12-03): that night's scheduled calls were not missed."""
    cron = "30 21 * * 1-5"
    manual = {"task": "daily", "source": "manual", "state": "done", "called_at": at(date(2026, 12, 8), 11), "detail": {"steps": []}}
    now = at(date(2026, 12, 8), 11, 30)
    assert pipeline._night_state("watchdog", MON, [manual], cron, now, first_call=manual["called_at"]) == "unrecorded"
    assert pipeline._night_state("watchdog", MON, [manual], cron, now, first_call=at(MON, 17)) == "missed"


def test_call_states():
    now = at(MON, 21, 40)
    did = {"task": "daily", "state": "done", "called_at": at(MON, 17), "detail": {"steps": [{"name": "data", "state": "done"}]}}
    idle = {**did, "detail": {"steps": [{"name": "data", "state": "skipped"}]}}
    assert pipeline.call_state(did, now) == "ran" and pipeline.call_state(idle, now) == "nothing"
    assert pipeline.call_state({**did, "state": "running"}, now) == "failed"      # still running hours later: cut off
    assert pipeline.call_state({**did, "state": "running", "called_at": at(MON, 21, 30)}, now) == "running"
    assert pipeline.call_state({**did, "state": "error"}, now) == "failed"


def test_one_night(fresh):
    with fresh.connect() as conn:
        _call(conn, "daily", at(MON, 17, 0, ) + timedelta(seconds=4), "done", steps=[{"name": "data", "state": "done"}],
              status=202, seconds=2820)
        _call(conn, "daily", at(MON, 17, 30), "busy")
        for h in (18, 19, 20):                                        # 18:00-20:30 found nothing left; 21:00 never came
            _call(conn, "daily", at(MON, h), "done", steps=[{"name": "data", "state": "skipped"}])
            _call(conn, "daily", at(MON, h, 30), "done", steps=[{"name": "data", "state": "skipped"}])
        _call(conn, "daily", at(MON, 21, 30), "done", steps=[])
        _call(conn, "daily", at(MON, 21, 35), "done", source="manual", steps=[])
        _call(conn, "watchdog", at(MON, 21, 30), "problems", problems=["long_12m: no result file"])
        rid, _ = runs.start(conn, "data", MON, "-", "primary", code_version="t", started_at=at(MON, 17))
        runs.succeed(conn, rid)
    body = fresh.client(now=lambda: at(MON, 21, 40)).get("/api/pipeline").json()
    assert body["night"]["day"] == "2026-12-07" and body["night"]["grading_day"] == "2026-12-08" and body["night"]["next"] is None
    daily = [t["state"] for t in body["ticks"] if t["task"] == "daily"]
    assert daily == ["ran", "busy"] + ["nothing"] * 6 + ["missed", "nothing", "upcoming", "upcoming"]
    assert [t["state"] for t in body["ticks"] if t["task"] == "watchdog"] == ["problems"]
    assert [c["source"] for c in body["others"]] == ["manual"]                     # a call the schedule didn't make
    assert body["watchdog"]["problems"] == ["long_12m: no result file"]
    assert [s["key"] for s in body["steps"]] == ["data", "checks", "features", "results", "paper"]
    assert body["steps"][0]["status"] == "succeeded" and body["steps"][1]["status"] == "passed"
    assert body["steps"][2]["status"] == "none" and body["steps"][3]["of"] == len(body["strategies"])
    jobs = {j["name"]: j for j in body["jobs"]}
    assert jobs["quantlab-daily"]["per_night"] == 12 and jobs["quantlab-daily"]["next"].startswith("2026-12-07T22:00")
    assert jobs["quantlab-watchdog"]["next"].startswith("2026-12-08T21:30")
    nights = jobs["quantlab-daily"]["nights"]
    assert len(nights) == 10 and nights[-1] == {"night": "2026-12-07", "state": "ok"}
    assert nights[-2]["state"] == "unrecorded"                                      # before the first recorded call
    assert jobs["quantlab-watchdog"]["nights"][-1]["state"] == "problems"
    friday = fresh.client(now=lambda: at(MON, 21, 40)).get("/api/pipeline", params={"night": "2026-12-04"}).json()
    assert friday["night"]["next"] == "2026-12-07" and {t["state"] for t in friday["ticks"]} == {"unrecorded"}
    assert fresh.client().get("/api/pipeline", params={"night": "2026-12-05"}).status_code == 400   # Saturday
