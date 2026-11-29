"""The cloud runner: the token on /run, a queued run executed once, failures recorded on the row, start() not waiting."""
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from quantlab import runner
from quantlab.core.settings import Settings
from quantlab.research import experiments as E
from quantlab.runner.app import create_app

RUN = "20261128T140000-00000a"


def _queue(conn, run_id=RUN, name="long_12m", start="2024-11-01", end="2024-11-29"):
    E.record_start(conn, {"run_id": run_id, "kind": "backtest", "name": name, "code_version": "test", "where": "cloud",
                          "status": "queued", "requested_by": "a@x.com",
                          "params": {"start": start, "end": end, "params": {}, "evaluate": None}})


def test_run_needs_the_token(tmp_path):
    s = Settings(data_root=tmp_path, runner_token="secret")
    calls = []
    c = TestClient(create_app(s, execute=lambda st, rid: calls.append(rid) or {"run_id": rid, "status": "completed"}))
    assert c.get("/health").json() == {"ok": True}
    assert c.post("/run", json={"run_id": RUN}).status_code == 401
    assert c.post("/run", json={"run_id": RUN}, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.post("/run", json={"run_id": "../x"}, headers={"Authorization": "Bearer secret"}).status_code == 400
    assert c.post("/run", json={"run_id": RUN}, headers={"Authorization": "Bearer secret"}).json()["status"] == "completed"
    assert calls == [RUN]


def test_runner_refuses_to_start_without_a_token(tmp_path):
    with pytest.raises(RuntimeError, match="QCLAB_RUNNER_TOKEN"):
        create_app(Settings(data_root=tmp_path))


def test_execute_runs_a_queued_backtest_once(fresh_store, pg, connect):
    s = Settings(data_root=fresh_store.root, database_url=pg, code_version="test")
    with connect() as conn:
        _queue(conn)
    assert runner.execute(s, RUN, open_store=lambda _: fresh_store) == {"run_id": RUN, "status": "completed"}
    assert runner.execute(s, RUN, open_store=lambda _: fresh_store)["status"] == "skipped"
    with connect() as conn:
        row = E.get(conn, RUN)
    assert row["status"] == "completed" and row["place"] == "cloud" and row["requested_by"] == "a@x.com"
    assert row["summary"]["statistics"] is not None and row["progress"]["day"] == "2024-11-29"
    assert (fresh_store.root / "runs" / RUN / "run.json").exists()


def test_execute_records_what_goes_wrong(fresh_store, pg, connect):
    s = Settings(data_root=fresh_store.root, database_url=pg, code_version="test")
    with connect() as conn:
        _queue(conn, name="no_such_strategy")
        _queue(conn, run_id="20261128T140000-00000b")
    assert runner.execute(s, RUN, open_store=lambda _: fresh_store)["status"] == "failed"
    assert runner.execute(s, "20261128T140000-00000b", open_store=lambda _: None)["status"] == "failed"
    with connect() as conn:
        assert "no_such_strategy" in E.get(conn, RUN)["error"]
        assert "not ready" in E.get(conn, "20261128T140000-00000b")["error"]


def test_start_does_not_wait(monkeypatch):
    def slow(*a, **k):
        raise httpx.ReadTimeout("still running")
    monkeypatch.setattr(httpx, "post", slow)
    assert runner.start("https://runner", "t", RUN) == {"started": True}

    def down(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "post", down)
    out = runner.start("https://runner", "t", RUN)
    assert out["started"] is False and "Runner unavailable" in out["error"]
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(500, text="boom"))
    assert "HTTP 500" in runner.start("https://runner", "t", RUN)["error"]


def test_settings_read_the_runner(tmp_path):
    from quantlab.core.settings import load
    s = load({"QUANTLAB_DATA": str(tmp_path), "QCLAB_RUNNER_URL": "https://r.run.app/", "QCLAB_RUNNER_TOKEN": "x"})
    assert s.runner_url == "https://r.run.app" and s.runner_token == "x"
    assert replace(s, runner_url=None).runner_url is None
