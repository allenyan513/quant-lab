"""Experiment registry: with a database and without; an exception is recorded as a failure."""
import json
import re

import pytest

from quantlab.core.settings import Settings
from quantlab.research import experiments as E


def _settings(store, url=None):
    return Settings(data_root=store.root, database_url=url, code_version="test")


def test_run_id_format():
    assert re.fullmatch(r"\d{8}T\d{6}-[0-9a-f]{6}", E.new_run_id())


def test_study_without_database(fresh_store):
    with E.study("single_factor", {"factor": "roic"}, store=fresh_store, settings=_settings(fresh_store)) as run:
        run.save_evaluation({"horizon": 12, "grid": "M", "summary": {"main": 1.5, "main_t": float("nan")},
                             "monthly": [], "yearly": []})
    meta = json.loads((run.run_dir / "run.json").read_text())
    assert meta["status"] == "completed" and meta["kind"] == "study" and meta["data_version"] == fresh_store.version
    assert meta["where"] == "local" and meta["finished_at"]
    ev = json.loads((run.run_dir / "evaluation.json").read_text())
    assert ev["summary"]["main_t"] is None                       # NaN is written as null
    assert run.summary["main"] == 1.5 and run.trial is None
    assert [r["run_id"] for r in E.local_runs(fresh_store.root, name="single_factor")] == [run.run_id]


def test_study_failure_is_recorded(fresh_store):
    with pytest.raises(ZeroDivisionError):
        with E.study("broken", store=fresh_store, settings=_settings(fresh_store)) as run:
            _ = 1 / 0
    meta = json.loads((run.run_dir / "run.json").read_text())
    assert meta["status"] == "failed" and "ZeroDivisionError" in meta["error"]
    assert "ZeroDivisionError" in (run.run_dir / "log.txt").read_text()


def test_table_functions(db):
    run = {"run_id": "20261118T000000-aaaaaa", "kind": "backtest", "name": "grades_long", "params": {"model": "v4"},
           "code_version": "abc", "data_version": "v1", "where": "cloud", "status": "queued"}
    E.record_start(db, run)
    assert E.get(db, run["run_id"])["status"] == "queued"
    E.record_start(db, {**run, "status": "running", "execution": "exec-1"})          # queued becomes running
    row = E.get(db, run["run_id"])
    assert row["status"] == "running" and row["execution"] == "exec-1" and row["place"] == "cloud"
    E.record_finish(db, run["run_id"], "completed", {"main": 3.1})
    row = E.get(db, run["run_id"])
    assert row["status"] == "completed" and row["summary"] == {"main": 3.1} and row["finished_at"]
    E.record_start(db, {**run, "run_id": "20261118T000001-bbbbbb", "params": {"model": "v5"}, "status": "running"})
    E.record_start(db, {**run, "run_id": "20261118T000002-cccccc", "params": {"model": "v4"}, "status": "running"})
    E.record_finish(db, "20261118T000002-cccccc", "failed", error="RuntimeError('broken')")
    assert E.trials(db, "grades_long") == 2                      # v4 tried twice, counts as one set of parameters
    assert len(E.find(db, name="grades_long")) == 3 and len(E.find(db, name="grades_long", limit=2)) == 2
    assert E.find(db, kind="study") == []
    assert [r["run_id"] for r in E.find(db, status="failed")] == ["20261118T000002-cccccc"]
    assert E.get(db, "nope") is None
    with pytest.raises(ValueError):
        E.record_finish(db, run["run_id"], "running")
    with pytest.raises(ValueError):
        E.record_start(db, {**run, "kind": "other"})


def test_study_with_database(fresh_store, connect):
    s = _settings(fresh_store)
    with E.study("single_factor", {"factor": "roic"}, store=fresh_store, settings=s, connect=connect) as run:
        assert run.trial == 1
        run.summary = {"main": 2.0}
    with pytest.raises(RuntimeError):
        with E.study("single_factor", {"factor": "sue"}, store=fresh_store, settings=s, connect=connect) as run2:
            assert run2.trial == 2
            raise RuntimeError("on purpose")
    with connect() as conn:
        a, b = E.get(conn, run.run_id), E.get(conn, run2.run_id)
        assert a["status"] == "completed" and a["summary"] == {"main": 2.0} and a["kind"] == "study"
        assert b["status"] == "failed" and "on purpose" in b["error"]
        assert E.trials(conn, "single_factor") == 2


def test_seed_database_fills_experiments(connect, fresh_store):
    """When the experiments table exists, seed_database creates a few registrations: migration 020 matches them."""
    from quantlab.testing.seed import seed_database
    with connect() as conn:
        seed_database(conn, fresh_store, days=3)
        rows = E.find(conn, kind="backtest")
    assert len(rows) == 3 and {r["status"] for r in rows} == {"completed", "failed"}


def test_draft_and_database_trouble_do_not_block_research(fresh_store, connect, capsys):
    """A draft (register=False) does not go into the database; when the database is unreachable, one warning and the
    study finishes as usual."""
    s = _settings(fresh_store)
    with E.study("short_draft", {"a": 1}, store=fresh_store, settings=s, connect=connect, register=False) as run:
        run.summary = {"main": 1.0}
    with connect() as conn:
        assert E.find(conn, kind="study") == []
    assert json.loads((run.run_dir / "run.json").read_text())["status"] == "completed"

    def broken():
        raise OSError("cannot connect")
    with E.study("short_offline", {"a": 2}, store=fresh_store, settings=s, connect=broken) as run:
        run.summary = {"main": 2.0}
    assert "not registered in the database" in capsys.readouterr().out
    assert json.loads((run.run_dir / "run.json").read_text())["summary"] == {"main": 2.0}



def _queue(conn, run_id, who):
    E.record_start(conn, {"run_id": run_id, "kind": "backtest", "name": "long_12m", "params": {}, "code_version": "test",
                          "where": "cloud", "status": "queued", "requested_by": who})


def test_cloud_run_is_claimed_once_and_counted(connect):
    """A queued cloud run: the runner claims it once; active() counts queued and running ones, overall and per person."""
    with connect() as conn:
        _queue(conn, "20261128T140000-000001", "a@x.com")
        _queue(conn, "20261128T140000-000002", "b@x.com")
        assert E.active(conn) == 2 and E.active(conn, "a@x.com") == 1 and E.active(conn, "c@x.com") == 0
        row = E.claim(conn, "20261128T140000-000001")
        assert row["status"] == "running" and row["requested_by"] == "a@x.com"
        assert E.claim(conn, "20261128T140000-000001") is None           # never twice
        assert E.claim(conn, "nope") is None
        E.record_progress(conn, row["run_id"], {"day": "2020-01-02", "done": 10, "total": 100})
        assert E.get(conn, row["run_id"])["progress"]["done"] == 10
        E.record_finish(conn, row["run_id"], "completed", {"statistics": {}})
        assert E.active(conn) == 1 and E.active(conn, "a@x.com") == 0


def test_stale_cloud_runs_expire(connect):
    """A cloud run older than the limit (the runner was cut off) is marked failed; laptop runs are left alone."""
    with connect() as conn:
        _queue(conn, "20261128T140000-000003", "a@x.com")
        E.record_start(conn, {"run_id": "20261128T140000-000004", "kind": "backtest", "name": "long_12m", "params": {},
                              "code_version": "test", "where": "local", "status": "running"})
        conn.execute("update experiments set started_at = now() - interval '2 hours'")
        assert E.expire(conn) == 1
        row = E.get(conn, "20261128T140000-000003")
        assert row["status"] == "failed" and "Timed out" in row["error"]
        assert E.get(conn, "20261128T140000-000004")["status"] == "running"
