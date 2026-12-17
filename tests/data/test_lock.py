"""The pipeline lock (quantlab/data/lock.py): an OS file lock on a plain data directory, a lock object in the master copy otherwise."""
import json
import threading
from datetime import UTC, datetime, timedelta

from quantlab.core.settings import Settings
from quantlab.data import lock, sync


def test_local_lock_is_exclusive_and_released(settings):
    with lock.held(settings) as a:
        assert a
        with lock.held(settings) as b:
            assert not b                                   # a second taker in the same process is refused too
    with lock.held(settings) as c:
        assert c                                           # released on leaving


def test_local_lock_can_wait(settings):
    got = []
    outer = lock.held(settings)
    assert outer.__enter__()

    def other():
        with lock.held(settings, wait=True) as g:
            got.append(g)
    t = threading.Thread(target=other)
    t.start()
    t.join(0.3)
    assert got == []                                       # still waiting
    outer.__exit__(None, None, None)
    t.join(10)
    assert got == [True]


def _mastered(tmp_path):
    master = tmp_path / "master"
    master.mkdir()
    return Settings(data_root=tmp_path / "data", mode="cloud", data_origin=str(master), code_version="test"), master


def test_master_lock_is_an_object_in_the_master(tmp_path):
    s, master = _mastered(tmp_path)
    other = Settings(data_root=tmp_path / "laptop", mode="cloud", data_origin=str(master), code_version="test")
    with lock.held(s) as a:
        assert a and json.loads((master / lock.LOCK_REL).read_text())["owner"]
        with lock.held(other) as b:
            assert not b                                   # another machine sharing the master is refused
    assert (master / lock.LOCK_REL).read_text() == lock.FREE
    with lock.held(other) as c:
        assert c


def test_a_stale_master_lock_is_taken_over(tmp_path, monkeypatch, capsys):
    s, master = _mastered(tmp_path)
    old = datetime.now(UTC) - timedelta(seconds=lock.STALE + 5)
    sync._put(master / lock.LOCK_REL, json.dumps({"owner": "dead", "host": "x", "at": old.isoformat()}).encode())
    with lock.held(s) as got:
        assert got
    assert "lock.taken_over" in capsys.readouterr().out
    fresh = datetime.now(UTC).isoformat()
    sync._put(master / lock.LOCK_REL, json.dumps({"owner": "alive", "host": "x", "at": fresh}).encode())
    with lock.held(s) as got:
        assert not got                                     # a holder that keeps rewriting it is respected


def test_the_heartbeat_rewrites_the_lock(tmp_path, monkeypatch):
    s, master = _mastered(tmp_path)
    monkeypatch.setattr(lock, "HEARTBEAT", 0.05)
    with lock.held(s):
        first = (master / lock.LOCK_REL).read_text()
        for _ in range(100):
            threading.Event().wait(0.02)
            if (master / lock.LOCK_REL).read_text() != first:
                break
        assert (master / lock.LOCK_REL).read_text() != first
