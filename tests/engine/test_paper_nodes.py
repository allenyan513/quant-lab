"""ql live nodes on the simulated broker (quantlab/live/node.py, quantlab/cli/live.py): a node keeps one trader, and the strategy in it, from tick
to tick; a tick trades every day that is due and catches up after a gap; a node's state reads running, crashed, stopped or
failed; the loop stops on its stop file, or when the strategy fails; an account is never fetched from or sent to the bucket."""
import dataclasses
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, date, datetime

import pytest

from quantlab.cli import main
from quantlab.core.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data import mirror
from quantlab.data.store import Store, updated_through
from quantlab.engine import registry
from quantlab.live import node, paper

CODE = """from quantlab.strategy import *

class Daily(Algorithm):
    def initialize(self):
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)
        self.mornings = 0
    def morning(self):
        self.mornings += 1
        self.market_order(self.spy, 2, tag=f"morning {self.mornings}")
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


def _loop(settings, monkeypatch, ticks: int, every: int = 120):
    """node.run with a clock that jumps: it stops (its stop file) after `ticks` ticks at most."""
    clock, real, n = [0.0], node.tick, [0]

    def counted(s, name, trader):
        n[0] += 1
        if n[0] >= ticks:
            (node.folder(settings, name) / "stop").touch()
        return real(s, name, trader)
    monkeypatch.setattr(node, "tick", counted)

    def sleep(seconds):
        clock[0] += seconds
    node.run(settings, "daily", every=every, sleep=sleep, clock=lambda: clock[0])
    return (node.folder(settings, "daily") / "node.log").read_text(encoding="utf-8")


def test_the_loop_ticks_until_its_stop_file(settings, monkeypatch):
    ticks = []

    def fake_tick(s, name, trader):
        ticks.append(trader)
        return {"state": "skipped", "detail": "nothing new", "latest": "2024-11-29"}
    monkeypatch.setattr(node, "tick", fake_tick)
    log = _loop(settings, monkeypatch, 2)
    state = node.read_state(settings, "daily")
    assert len(ticks) == 2 and ticks[0] is ticks[1]                             # one trader for the node's whole life
    assert state["pid"] is None and state["last_result"]["state"] == "skipped" and state["ticking"] is None
    assert "node started" in log and log.count("skipped: nothing new") == 2 and log.rstrip().endswith("node stopped")
    assert node.status(settings, "daily") == node.STOPPED and not (node.folder(settings, "daily") / "stop").exists()


def test_the_node_keeps_the_strategy_in_memory_from_tick_to_tick(settings, daily, cut, monkeypatch):
    """Three wake-ups, each with one more day of data: one segment, and the strategy's own count goes on."""
    days = iter(cal.sessions_between(date(2024, 12, 2), date(2024, 12, 4)))
    monkeypatch.setattr(node, "Store", lambda root: cut(next(days)))
    _loop(settings, monkeypatch, 3)
    index = paper.read_days(settings.data_root, "daily", "a1")
    assert [r["day"] for r in index["days"]] == ["2024-12-02", "2024-12-03", "2024-12-04"]
    last = paper.read_day(settings.data_root, "daily", "a1", date(2024, 12, 4))
    assert [o["tag"] for o in last["open_orders"]] == ["morning 3"] and last["positions"][0]["quantity"] == 4
    [a1] = paper.read_accounts(settings.data_root, "daily")["accounts"]
    assert [s["reason"] for s in a1["segments"]] == ["new account"]
    assert (node.folder(settings, "daily") / "a1" / "runs" / "s1" / "equity.csv").is_file()     # closed when the node stopped
    assert (node.folder(settings, "daily") / "report.html").is_file()


def test_the_node_stops_when_the_strategy_fails(settings, daily, monkeypatch):
    """A strategy that raises is not tried again every ten minutes: the node stops, and says why."""
    (daily / "daily" / "main.py").write_text(CODE.replace("self.mornings += 1", "self.mornings += 1 / 0"))
    log = _loop(settings, monkeypatch, 5)
    state = node.read_state(settings, "daily")
    assert state["pid"] is None and "ZeroDivisionError" in state["failed"] and state["last_result"]["state"] == "failed"
    assert node.status(settings, "daily") == node.FAILED
    assert log.count("  failed: ") == 1 and "node stopped: the strategy failed" in log
    assert node.stop(settings, "daily") is True                                 # nothing to stop


def test_the_node_stops_when_the_strategy_folder_is_gone(settings, monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "STRATEGIES", tmp_path / "nothing")
    log = _loop(settings, monkeypatch, 5)
    assert node.status(settings, "daily") == node.FAILED and log.count("no strategy 'daily'") == 1


def test_a_failure_that_is_not_the_strategys_is_tried_again(settings, daily, monkeypatch):
    calls = []

    def flaky(s, log=None):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("the data copy could not be read")
    monkeypatch.setattr(mirror, "ensure_fresh", flaky)
    log = _loop(settings, monkeypatch, 2)
    assert len(calls) == 2 and "OSError: the data copy could not be read (tried again at the next wake-up)" in log
    assert node.read_state(settings, "daily")["last_result"]["state"] == "done" and node.status(settings, "daily") == node.STOPPED


def _behind(monkeypatch, settings, catch_up, state="catch_up"):
    """The data is loaded and a trading day behind the last close; setup.catch_up is `catch_up`. -> the day that is due."""
    from quantlab.data import load
    from quantlab.jobs import setup
    due = cal.next_session(updated_through(Store(settings.data_root)))
    monkeypatch.setattr(load, "last_settled_session", lambda now=None: due)
    monkeypatch.setattr(setup, "state", lambda s: state)
    monkeypatch.setattr(setup, "catch_up", catch_up)
    return due


def test_the_node_updates_the_data_when_it_is_behind(settings, monkeypatch):
    """Nobody runs `ql data update` every evening for a node (2026-12-21): it does what that command does, and only when
    the data is behind the last close."""
    calls, said = [], []
    due = _behind(monkeypatch, settings, lambda s, day, log: calls.append(day) or log("12 calls to the data source"))
    assert node.follow(settings, said.append) == "" and calls == [due]
    assert said == [f"the data ends {cal.prev_session(due)}: updating it to {due}", "  12 calls to the data source"]
    monkeypatch.setattr("quantlab.data.load.last_settled_session", lambda now=None: cal.prev_session(due))
    assert node.follow(settings, said.append) == "" and calls == [due]          # up to date: the source is not asked


@pytest.mark.parametrize(("error", "words"), [
    (DataNotReady("SPY missing"), "the data source doesn't have {due}'s close yet (SPY missing)"),
    (DataCheckFailed([]), "a data check failed, so {due} was not written"),
    (QuantLabError("Another QuantLab job is writing data/", fix="wait for it"), "Another QuantLab job is writing data/ (wait for it)"),
    (OSError("no route to host"), "the data was not updated to {due}: OSError: no route to host"),
])
def test_a_data_update_that_fails_is_said_and_the_node_goes_on(settings, monkeypatch, error, words):
    def fails(s, day, log):
        raise error
    said = []
    due = _behind(monkeypatch, settings, fails)
    why = node.follow(settings, said.append)
    assert words.format(due=due) in why and said[-1] == f"{why}; asked again in 30 minutes"


def test_in_cloud_mode_a_node_only_follows_what_the_data_node_wrote(settings, monkeypatch):
    """Allen 2026-12-21: the data node (the service that runs the daily pipeline) is the one writer of the master copy. A
    live node on a laptop working on it never updates the data: behind, it says it is waiting."""
    master = settings.data_root.parent / "master"
    cloud = dataclasses.replace(settings, mode="cloud", data_origin=str(master))
    due = _behind(monkeypatch, cloud, lambda *a, **k: pytest.fail("a live node wrote the master copy"))
    asked, said = [], []
    monkeypatch.setattr(mirror, "ensure_fresh", lambda s, force=False, log=None: asked.append(1))
    why = node.follow(cloud, said.append)
    assert f"waiting for the data node to write {due} to {master}" in why and asked == [1]
    assert said == [f"{why}; said again in 30 minutes if it is still so"]
    monkeypatch.setattr("quantlab.data.load.last_settled_session", lambda now=None: cal.prev_session(due))
    assert node.follow(cloud, said.append) == "" and len(said) == 1          # the data node has written it: nothing to say


def test_data_a_person_must_start_is_left_alone(settings, monkeypatch):
    """The fake data (every test's), a first load stopped midway, no data: `ql data update` asks before those; a node doesn't."""
    for state in ("fake", "resume", "first"):
        _behind(monkeypatch, settings, lambda *a, **k: pytest.fail("the node updated data nobody loaded"), state=state)
        assert node.follow(settings, lambda message: None) == ""


def test_the_loop_asks_the_source_again_only_after_a_while(settings, monkeypatch):
    asked = []
    monkeypatch.setattr(node, "follow", lambda s, say: asked.append(1) or "the data source doesn't have the close yet")
    monkeypatch.setattr(node, "tick", lambda s, name, trader: {"state": "skipped", "detail": "nothing new", "latest": None})
    _loop(settings, monkeypatch, 20, every=600)                                 # 20 wake-ups, 10 minutes apart
    assert len(asked) == 7                                                      # one in three: DATA_RETRY is 30 minutes
    asked.clear()
    monkeypatch.setattr(node, "follow", lambda s, say: asked.append(1) and "")
    monkeypatch.setattr(node, "tick", lambda s, name, trader: {"state": "skipped", "detail": "nothing new", "latest": None})
    _loop(settings, monkeypatch, 5, every=600)
    assert len(asked) == 5                                                      # nothing wrong: looked at on every wake-up


def test_a_second_node_for_the_same_strategy_does_not_start(settings, monkeypatch):
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    node._write_state(settings, "daily", pid=other.pid, every=60, heartbeat=time.time())
    monkeypatch.setattr(node, "tick", lambda *a: pytest.fail("a second node ticked"))
    node.run(settings, "daily", every=60)
    other.kill()
    assert "is this strategy's node already" in (node.folder(settings, "daily") / "node.log").read_text()
    assert node.read_state(settings, "daily")["pid"] == other.pid               # the first node's state is left alone


def test_a_tick_catches_up_every_day_it_missed(settings, fresh_store, daily, cut, monkeypatch):
    """The account was last traded a week before the data's last day (the laptop was off): one tick trades every day since,
    then the next tick has nothing new. report.html is written; nothing touches the bucket."""
    monkeypatch.setattr(mirror, "upload", lambda *a, **k: pytest.fail("uploaded while the cloud is off"))
    last = updated_through(fresh_store)
    opened = last
    for _ in range(5):                                         # the account opened 5 sessions before the last day of data
        opened = cal.prev_session(opened)
    s = paper.PaperStrategy("daily", daily / "daily", registry.code_fingerprint(daily / "daily") or "")
    before = paper.Trader(settings)
    before.tick(cut(opened), s, opened, now=datetime(2024, 1, 2, tzinfo=UTC))
    before.close()
    trader = paper.Trader(settings)
    got = node.tick(settings, "daily", trader)
    assert got["state"] == "done" and got["latest"] == last.isoformat() and "(5 days written)" in got["detail"]
    index = paper.read_days(settings.data_root, "daily", "a1")
    assert [r["day"] for r in index["days"]] == [d.isoformat() for d in cal.sessions_between(opened, last)]
    assert paper.read_day(settings.data_root, "daily", "a1", last)["positions"][0]["quantity"] == 10     # 2 a day, each day traded
    assert (node.folder(settings, "daily") / "report.html").is_file()
    again = node.tick(settings, "daily", trader)
    assert again["state"] == "skipped" and again["detail"].startswith("nothing new")
    trader.close()


def test_the_bucket_copy_is_never_read(settings, tmp_path):
    """An origin that has an account for the same strategy: the laptop reads only its own files."""
    origin = tmp_path / "origin"
    (origin / "live" / "daily" / "sim").mkdir(parents=True)
    (origin / "live" / "daily" / "sim" / "index.json").write_text(json.dumps({"strategy": "daily", "accounts": [{"id": "cloud"}]}))
    (settings.data_root / mirror.MARK).write_text(str(origin) + "\n")
    assert paper.read_accounts(settings.data_root, "daily") is None
    (settings.data_root / mirror.MARK).unlink()


def test_ql_live_list_and_logs_with_no_node(settings, capsys):
    assert main(["live", "list"]) == 0
    assert "No nodes yet" in capsys.readouterr().out
    assert main(["live", "logs", "daily"]) == 1
    assert main(["live", "stop", "daily"]) == 0


def test_ql_live_start_says_so_when_the_strategy_fails_at_once(settings, daily, monkeypatch, capsys):
    def fake_spawn(s, name, every, broker="sim"):
        node._write_state(s, name, pid=None, failed="NameError: x", last_result={"state": "failed", "detail": "NameError: x"})
        return 1
    monkeypatch.setattr(node, "spawn", fake_spawn)
    assert main(["live", "start", "daily"]) == 1
    out = capsys.readouterr().out
    assert "could not trade: the node stopped" in out and "NameError: x" in out
    assert main(["live", "list"]) == 0
    assert "failed" in capsys.readouterr().out.splitlines()[1]
    assert main(["live", "stop", "daily"]) == 0


def test_ql_live_start_then_list(settings, daily, monkeypatch, capsys):
    def fake_spawn(s, name, every, broker="sim"):
        node._write_state(s, name, pid=os.getpid(), every=every, heartbeat=time.time(),
                          last_result={"state": "done", "detail": "1 day written", "latest": "2024-11-29"})
        return os.getpid()
    monkeypatch.setattr(node, "spawn", fake_spawn)
    assert main(["live", "start", "daily", "--every", "5m"]) == 0
    out = capsys.readouterr().out
    assert "Node started for daily on sim" in out and "every 5m" in out and "1 day written" in out
    assert main(["live", "start", "daily"]) == 0                              # already running: says so, starts nothing
    assert "has a node running on sim already" in capsys.readouterr().out
    assert main(["live", "list"]) == 0
    row = capsys.readouterr().out.splitlines()[1]
    assert row.startswith("daily") and "running" in row


def test_ql_live_start_does_not_wait_for_ever_on_a_long_first_tick(settings, daily, monkeypatch, capsys):
    monkeypatch.setattr(node, "spawn", lambda s, name, every, broker="sim": node._write_state(
        s, name, pid=os.getpid(), every=every, heartbeat=time.time(), last_result=None, ticking="now") and os.getpid())
    monkeypatch.setattr(node, "FIRST_WAIT", 1)
    assert node.first_result(settings, "daily", wait=1, sleep=lambda s: None) is None
    monkeypatch.setattr(node, "first_result", lambda s, name, **k: None)
    assert main(["live", "start", "daily"]) == 0
    assert "still on its first tick" in capsys.readouterr().out


@pytest.mark.slow
def test_a_real_node_starts_trades_and_stops(settings, fresh_store):
    """The node's life as its container lives it, on a strategy of the repository: the command the container runs (here a
    process of its own) opens the account and places the first orders, keeps a heartbeat, answers on its API, stops trading
    when asked (the stop file) but stays there, as it must in a container, and ends when it is told to (docker stop)."""
    name, port = "momentum_top20", node.free_port(settings, "momentum_top20")
    d = node.folder(settings, name)
    d.mkdir(parents=True)
    command = [sys.executable, "-m", "quantlab.live.node", "run", name, "--every", "60", "--port", str(port), "--hold"]

    def ask(path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
            return json.loads(r.read())
    with (d / "node.log").open("a") as out:
        proc = subprocess.Popen(command, stdout=out, stderr=out)
    try:
        node._write_state(settings, name, pid=proc.pid, every=60, heartbeat=time.time())      # as spawn() leaves it
        first = node.first_result(settings, name, wait=120)
        assert first and first["state"] == "done", (d / "node.log").read_text()
        assert node.status(settings, name) == node.RUNNING and node.read_state(settings, name)["pid"] == proc.pid
        index = paper.read_days(settings.data_root, name, "a1")
        assert index["latest"] == updated_through(fresh_store).isoformat()
        got = ask("/status")
        assert got["status"] == "running" and got["account"]["latest"] == index["latest"]
        assert ask("/account")["equity"] == index["days"][-1]["equity"]

        (d / "stop").touch()                                                     # ql live stop
        for _ in range(900):
            if not node.read_state(settings, name).get("pid"):
                break
            time.sleep(0.1)
        assert node.status(settings, name) == node.STOPPED
        assert proc.poll() is None and ask("/health")["status"] == "stopped"     # still there, and says it has stopped
        proc.send_signal(signal.SIGTERM)                                         # its container is removed
        assert proc.wait(30) == 0
    finally:
        proc.kill()
    log = (d / "node.log").read_text(encoding="utf-8")
    assert "node started" in log and "API at http://127.0.0.1:" in log and log.rstrip().endswith("node stopped")
    with pytest.raises(OSError):
        urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2)

    proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)   # Docker starts the container again
    try:
        time.sleep(3)
        assert proc.poll() is None and node.status(settings, name) == node.STOPPED          # a stopped node stays stopped
        assert (d / "node.log").read_text(encoding="utf-8") == log
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(30) == 0
    finally:
        proc.kill()
