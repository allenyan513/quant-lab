"""Run records of the daily pipeline as files (quantlab/jobs/runs.py)."""
import json
from datetime import date

import pytest

from quantlab.core.settings import Settings
from quantlab.jobs.runs import RunBook

D = date(2026, 11, 20)


def test_run_lifecycle(settings):
    book = RunBook(settings)
    run_id, attempt = book.start("long_12m", D, "v5", code_version="abc1234", data_version="d1")
    assert attempt == 1
    book.note(run_id, data_through=date(2026, 11, 19), data_version="d2")
    book.succeed(run_id)
    got = RunBook(settings).last_run("long_12m", D, "v5")                 # read back from the file
    assert (got["status"], got["data_version"], got["data_through"], got["code_version"]) == \
        ("succeeded", "d2", "2026-11-19", "abc1234")
    assert json.loads((settings.data_root / "jobs/runs/2026-11-20.json").read_text())[0]["run_id"] == run_id


def test_failures_attempts_and_abandoned(settings):
    book = RunBook(settings)
    first, _ = book.start("data", D, "-", code_version="c")
    book.fail(first, "data_check_failed", "x" * 5000)
    second, attempt = book.start("data", D, "-", code_version="c")
    assert attempt == 2
    assert book.failures("data", D, "data_check_failed") == 1
    assert len(book.last_run("data", D, "-")["error"] or "") == 0 and book.last_run("data", D, "-")["attempt"] == 2
    closed = RunBook(settings).close_abandoned(D)                       # a new process: the running one died
    assert [r["run_id"] for r in closed] == [second]
    rows = RunBook(settings).day(D)
    assert [r["status"] for r in rows] == ["failed", "failed"] and len(rows[0]["error"]) == 4000
    with pytest.raises(ValueError):
        book.note(first, counts={"S": 1})


def test_records_go_to_the_master_copy(tmp_path):
    master = tmp_path / "master"
    master.mkdir()
    s = Settings(data_root=tmp_path / "data", mode="cloud", data_origin=str(master), code_version="test")
    run_id, _ = RunBook(s).start("features", D, "-", code_version="c")
    laptop = Settings(data_root=tmp_path / "laptop", mode="cloud", data_origin=str(master), code_version="test")
    assert RunBook(laptop).last_run("features", D, "-")["run_id"] == run_id
