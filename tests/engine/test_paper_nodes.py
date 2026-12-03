"""ql paper nodes (quantlab/live/node.py, quantlab/cli/paper.py): a tick trades every day that is due and catches up after a
gap; one tick per strategy at a time; a node's state reads running, crashed or stopped; the loop stops on its stop file;
with the cloud off (paper.CLOUD) an account is never fetched from or sent to the bucket."""
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime

import pytest

from quantlab.cli import main
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data.store import updated_through
from quantlab.engine import context, registry
from quantlab.live import node, paper

CODE = """from AlgorithmImports import *

class Daily(QCAlgorithm):
    def initialize(self):
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)
    def morning(self):
        self.market_order(self.spy, 2, tag="morning")
"""


@pytest.fixture
def daily(tmp_path, monkeypatch):
    root = tmp_path / "strategies"
    (root / "daily").mkdir(parents=True)
    (root / "daily" / "main.py").write_text(CODE)
    (root / "daily" / "config.json").write_text("{}")
    monkeypatch.setattr(registry, "STRATEGIES", root)
    return root


@pytest.fixture
def settings(fresh_store, monkeypatch):
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    return Settings(data_root=fresh_store.root, code_version="test")


def dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


@pytest.mark.parametrize(("text", "seconds"), [("10m", 600), ("90s", 90), ("1h", 3600), ("45", 45)])
def test_every(text, seconds):
    assert node.parse_every(text) == seconds


@pytest.mark.parametrize("text", ["10x", "5s", "soon"])
def test_every_refused(text):
    with pytest.raises(ValueError):
        node.parse_every(text)


def test_status_from_the_heartbeat_and_the_pid(settings):
    assert node.status(settings, "daily") == node.NEVER
    node._write_state(settings, "daily", pid=os.getpid(), every=60, heartbeat=time.time())
    assert node.status(settings, "daily") == node.RUNNING
    assert node.status(settings, "daily", now=time.time() + 60 * node.STALE_BEATS + 5) == node.CRASHED   # went quiet
    node._write_state(settings, "daily", pid=dead_pid(), heartbeat=time.time())
    assert node.status(settings, "daily") == node.CRASHED                       # killed, or the laptop restarted
    assert node.stop(settings, "daily") is True and node.status(settings, "daily") == node.STOPPED


def test_one_tick_at_a_time(settings):
    with node._lock(settings, "daily"):
        (node.folder(settings, "daily") / "lock").write_text(str(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"]).pid))
        with pytest.raises(node.NodeError, match="trading already"):
            with node._lock(settings, "daily"):
                pass
    (node.folder(settings, "daily") / "lock").write_text(str(dead_pid()))   # left by a process that is gone: taken over
    with node._lock(settings, "daily"):
        pass
    assert not (node.folder(settings, "daily") / "lock").exists()


def test_the_loop_ticks_until_its_stop_file(settings, monkeypatch):
    ticks = []

    def fake_tick(s, name):
        ticks.append(name)
        if len(ticks) == 2:
            (node.folder(settings, name) / "stop").touch()
        return {"state": "skipped", "detail": "nothing new", "latest": "2024-11-29"}
    monkeypatch.setattr(node, "tick_in_child", fake_tick)
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds
    node.run(settings, "daily", every=120, sleep=sleep, clock=lambda: clock[0])
    state = node.read_state(settings, "daily")
    assert ticks == ["daily", "daily"] and state["pid"] is None and state["last_result"]["state"] == "skipped"
    log = (node.folder(settings, "daily") / "node.log").read_text(encoding="utf-8")
    assert "node started" in log and log.count("skipped: nothing new") == 2 and log.rstrip().endswith("node stopped")
    assert node.status(settings, "daily") == node.STOPPED and not (node.folder(settings, "daily") / "stop").exists()


def test_a_tick_catches_up_every_day_it_missed(settings, fresh_store, daily, monkeypatch):
    from quantlab.data import mirror
    """The account was last traded a week before the data's last day (the laptop was off): one tick writes every day since,
    then the next tick has nothing new. report.html is written; nothing touches the bucket (CLOUD off)."""
    monkeypatch.setattr(mirror, "upload", lambda *a, **k: pytest.fail("uploaded while the cloud is off"))
    last = updated_through(fresh_store)
    opened = last
    for _ in range(5):                                         # the account opened 5 sessions before the last day of data
        opened = cal.prev_session(opened)
    monkeypatch.setattr(context.Context, "data_last_day", property(lambda self: cal.prev_session(opened)))
    s = paper.PaperStrategy("daily", daily / "daily", registry.code_fingerprint(daily / "daily") or "")
    paper.step(settings, fresh_store, s, opened, now=datetime(2024, 1, 2, tzinfo=UTC))
    monkeypatch.undo()
    monkeypatch.setattr(registry, "STRATEGIES", daily)
    monkeypatch.setattr(mirror, "upload", lambda *a, **k: pytest.fail("uploaded while the cloud is off"))
    got = node.tick(settings, "daily")
    assert got["state"] == "done" and got["latest"] == last.isoformat() and "days written" in got["detail"]
    index = paper.read_days(settings.data_root, "daily", "a1")
    assert [r["day"] for r in index["days"]][-6:] == [d.isoformat() for d in cal.sessions_between(opened, last)][-6:]
    assert (node.folder(settings, "daily") / "report.html").is_file()
    again = node.tick(settings, "daily")
    assert again["state"] == "skipped" and again["detail"].startswith("nothing new")


def test_with_the_cloud_off_the_bucket_copy_is_never_read(settings, tmp_path, monkeypatch):
    """An origin that has an account for the same strategy: with CLOUD off the laptop reads only its own files."""
    origin = tmp_path / "origin"
    (origin / "paper" / "daily").mkdir(parents=True)
    (origin / "paper" / "daily" / "index.json").write_text(json.dumps({"strategy": "daily", "accounts": [{"id": "cloud"}]}))
    from quantlab.data import mirror
    (settings.data_root / mirror.MARK).write_text(str(origin) + "\n")
    assert paper.CLOUD is False and paper.read_accounts(settings.data_root, "daily") is None
    monkeypatch.setattr(paper, "CLOUD", True)
    assert paper.read_accounts(settings.data_root, "daily")["accounts"] == [{"id": "cloud"}]   # with it on: the bucket's
    (settings.data_root / mirror.MARK).unlink()


def test_the_pipeline_has_no_paper_step_while_the_cloud_is_off(settings):
    from dataclasses import replace

    from quantlab.jobs import steps
    deps = steps.real_deps(replace(settings, database_url="postgresql://nobody@127.0.0.1:1/none"))   # never connected here
    assert deps.paper_step is None and deps.paper_strategies is None


def test_ql_paper_list_and_logs_with_no_node(settings, capsys):
    assert main(["paper", "list"]) == 0
    assert "No paper nodes yet" in capsys.readouterr().out
    assert main(["paper", "logs", "daily"]) == 1
    assert main(["paper", "stop", "daily"]) == 0


def test_ql_paper_start_starts_no_node_when_the_first_tick_fails(settings, daily, monkeypatch, capsys):
    monkeypatch.setattr(node, "tick_in_child", lambda s, name: {"state": "failed", "detail": "NameError: x"})
    monkeypatch.setattr(node, "spawn", lambda *a: pytest.fail("a node was started"))
    assert main(["paper", "start", "daily"]) == 1
    assert "could not trade: no node started" in capsys.readouterr().out


def test_ql_paper_start_then_list(settings, daily, monkeypatch, capsys):
    monkeypatch.setattr(node, "tick_in_child", lambda s, name: {"state": "done", "detail": "1 day written", "latest": "2024-11-29"})

    def fake_spawn(s, name, every):
        node._write_state(s, name, pid=os.getpid(), every=every, heartbeat=time.time())
        return os.getpid()
    monkeypatch.setattr(node, "spawn", fake_spawn)
    assert main(["paper", "start", "daily", "--every", "5m"]) == 0
    out = capsys.readouterr().out
    assert "Paper node started for daily" in out and "every 5m" in out
    assert main(["paper", "start", "daily"]) == 0                              # already running: says so, starts nothing
    assert "has a node running already" in capsys.readouterr().out
    assert main(["paper", "list"]) == 0
    row = capsys.readouterr().out.splitlines()[1]
    assert row.startswith("daily") and "running" in row


@pytest.mark.slow
def test_a_real_node_starts_ticks_and_stops(settings, fresh_store, daily, monkeypatch):
    """The node's life as a teammate sees it: a detached process that ticks (here the tick fails, logged: the test's strategy
    folder is not in the repo the process sees), a heartbeat, then ql paper stop."""
    pid = node.spawn(settings, "daily", every=60)
    try:
        deadline = time.time() + 60
        while time.time() < deadline and not node.read_state(settings, "daily").get("last_tick"):
            time.sleep(0.5)
        state = node.read_state(settings, "daily")
        assert state.get("last_tick"), (node.folder(settings, "daily") / "node.log").read_text()
        assert node.status(settings, "daily") == node.RUNNING and state["pid"] == pid
    finally:
        assert node.stop(settings, "daily", wait=90) is True
    assert node.status(settings, "daily") == node.STOPPED
    log = (node.folder(settings, "daily") / "node.log").read_text(encoding="utf-8")
    assert "node started" in log and "node stopped" in log
