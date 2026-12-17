"""Experiment registry: the run directories (no database since 2026-12-14); an exception is recorded as a failure."""
import json
import re

import pytest

from quantlab.core.settings import Settings
from quantlab.research import experiments as E


def _settings(store):
    return Settings(data_root=store.root, code_version="test")


def test_run_id_format():
    assert re.fullmatch(r"\d{8}T\d{6}-[0-9a-f]{6}", E.new_run_id())


def test_study_writes_its_run_directory(fresh_store):
    with E.study("single_feature", {"feature": "roic"}, store=fresh_store, settings=_settings(fresh_store)) as run:
        run.save_evaluation({"horizon": 12, "grid": "M", "summary": {"main": 1.5, "main_t": float("nan")},
                             "monthly": [], "yearly": []})
    meta = json.loads((run.run_dir / "run.json").read_text())
    assert meta["status"] == "completed" and meta["kind"] == "study" and meta["data_version"] == fresh_store.version
    assert meta["where"] == "local" and meta["finished_at"] and meta["draft"] is False
    ev = json.loads((run.run_dir / "evaluation.json").read_text())
    assert ev["summary"]["main_t"] is None                       # NaN is written as null
    assert run.summary["main"] == 1.5 and run.trial == 1
    assert [r["run_id"] for r in E.local_runs(fresh_store.root, name="single_feature")] == [run.run_id]
    assert E.get(fresh_store.root, run.run_id)["summary"] == {"main": 1.5, "main_t": None}
    assert E.get(fresh_store.root, "nope") is None


def test_study_failure_is_recorded(fresh_store):
    with pytest.raises(ZeroDivisionError):
        with E.study("broken", store=fresh_store, settings=_settings(fresh_store)) as run:
            _ = 1 / 0
    meta = json.loads((run.run_dir / "run.json").read_text())
    assert meta["status"] == "failed" and "ZeroDivisionError" in meta["error"]
    assert "ZeroDivisionError" in (run.run_dir / "log.txt").read_text()
    assert [r["run_id"] for r in E.find(fresh_store.root, status="failed")] == [run.run_id]


def test_trials_count_parameter_sets_and_skip_drafts(fresh_store):
    s = _settings(fresh_store)
    with E.study("single_feature", {"feature": "roic"}, store=fresh_store, settings=s) as a:
        pass
    with E.study("single_feature", {"feature": "roic"}, store=fresh_store, settings=s) as b:
        pass
    with E.study("single_feature", {"feature": "sue"}, store=fresh_store, settings=s) as c:
        pass
    with E.study("single_feature", {"feature": "draft"}, store=fresh_store, settings=s, register=False) as d:
        assert d.trial is None
    assert (a.trial, b.trial, c.trial) == (1, 1, 2)                 # roic tried twice counts as one set of parameters
    assert E.trials(fresh_store.root, "single_feature") == 2
    assert len(E.find(fresh_store.root, name="single_feature")) == 3 and len(E.find(fresh_store.root, limit=2)) == 2
    assert E.find(fresh_store.root, kind="backtest") == []
    assert json.loads((d.run_dir / "run.json").read_text())["draft"] is True
