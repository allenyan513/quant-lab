"""实验登记（契约 K14）：有数据库和没数据库两种情况；异常时记为失败。"""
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
    assert ev["summary"]["main_t"] is None                       # NaN 写成 null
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
    E.record_start(db, {**run, "status": "running", "execution": "exec-1"})          # 从 queued 变成 running
    row = E.get(db, run["run_id"])
    assert row["status"] == "running" and row["execution"] == "exec-1" and row["place"] == "cloud"
    E.record_finish(db, run["run_id"], "completed", {"main": 3.1})
    row = E.get(db, run["run_id"])
    assert row["status"] == "completed" and row["summary"] == {"main": 3.1} and row["finished_at"]
    E.record_start(db, {**run, "run_id": "20261118T000001-bbbbbb", "params": {"model": "v5"}, "status": "running"})
    E.record_start(db, {**run, "run_id": "20261118T000002-cccccc", "params": {"model": "v4"}, "status": "running"})
    E.record_finish(db, "20261118T000002-cccccc", "failed", error="RuntimeError('坏了')")
    assert E.trials(db, "grades_long") == 2                      # v4 试了两次，算一组参数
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
            raise RuntimeError("故意的")
    with connect() as conn:
        a, b = E.get(conn, run.run_id), E.get(conn, run2.run_id)
        assert a["status"] == "completed" and a["summary"] == {"main": 2.0} and a["kind"] == "study"
        assert b["status"] == "failed" and "故意的" in b["error"]
        assert E.trials(conn, "single_factor") == 2


def test_seed_database_fills_experiments(connect, fresh_store):
    """M0 的 seed_database 在 experiments 表存在时会造几条登记：迁移 020 和它对得上。"""
    from quantlab.testing.fixtures import seed_database
    with connect() as conn:
        seed_database(conn, fresh_store, days=3)
        rows = E.find(conn, kind="backtest")
    assert len(rows) == 3 and {r["status"] for r in rows} == {"completed", "failed"}


def test_push_local_runs_to_the_database(fresh_store, connect):
    """本机没连库时做的研究只留在 run.json 里；push 把它们登记进库（后台的研究页读库），可以反复推。"""
    s = _settings(fresh_store)
    with E.study("short_ml_signal", {"features": ["a"]}, store=fresh_store, settings=s) as a:
        a.summary = {"main": 1.22, "main_t": 4.2}
    assert json.loads((a.run_dir / "run.json").read_text())["summary"] == {"main": 1.22, "main_t": 4.2}   # 主要数字留在本机
    with E.study("single_factor", {"factor": "roic"}, store=fresh_store, settings=s) as b:
        b.save_evaluation({"horizon": 12, "grid": "M", "summary": {"main": 0.5}, "monthly": [], "yearly": []})
    old = json.loads((b.run_dir / "run.json").read_text())
    old.pop("summary")                                           # 老的记录：run.json 里没有 summary，取 evaluation.json 的
    (b.run_dir / "run.json").write_text(json.dumps(old))
    with pytest.raises(RuntimeError), E.study("broken", store=fresh_store, settings=s):
        raise RuntimeError("boom")
    running = fresh_store.root / "runs" / "20260101T000000-aaaaaa"
    running.mkdir()
    (running / "run.json").write_text(json.dumps({"run_id": running.name, "kind": "study", "name": "x", "status": "running",
                                                  "code_version": "t", "where": "local"}))
    with connect() as conn:
        assert E.push(conn, fresh_store.root) == {"pushed": 3, "skipped": 1, "no_summary": 1}
        assert E.push(conn, fresh_store.root)["pushed"] == 3     # 再推一次：不重复
        rows = {r["name"]: r for r in E.find(conn, kind="study")}
    assert len(rows) == 3 and rows["short_ml_signal"]["summary"] == {"main": 1.22, "main_t": 4.2}
    assert rows["single_factor"]["summary"] == {"main": 0.5} and rows["single_factor"]["status"] == "completed"
    assert rows["broken"]["status"] == "failed" and "boom" in rows["broken"]["error"]
    meta = json.loads((a.run_dir / "run.json").read_text())
    from datetime import UTC
    assert f"{rows['short_ml_signal']['finished_at'].astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}" == meta["finished_at"]     # 时间是当时的，不是推的时候
    assert rows["short_ml_signal"]["place"] == "local" and rows["short_ml_signal"]["data_version"] == fresh_store.version
