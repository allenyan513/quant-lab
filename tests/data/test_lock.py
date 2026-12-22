"""The pipeline lock (quantlab/data/lock.py): a lock file in a plain data directory (one every process sees: a container too),
a lock object in the master copy otherwise."""
import json
import os
import subprocess
import sys
import threading
import time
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


def test_the_local_lock_is_a_file_that_is_gone_after(settings):
    path = settings.data_root / lock.LOCAL
    with lock.held(settings) as got:
        assert got and json.loads(path.read_text())["pid"] == os.getpid()
    assert not path.exists()


def test_another_process_is_refused_while_it_is_held(settings):
    code = ("import sys; from pathlib import Path; from quantlab.core.settings import Settings; from quantlab.data import lock\n"
            "with lock.held(Settings(data_root=Path(sys.argv[1]), code_version='t')) as got: print('got' if got else 'refused')")
    with lock.held(settings):
        out = subprocess.run([sys.executable, "-c", code, str(settings.data_root)], capture_output=True, text=True, check=True)
        assert out.stdout.strip() == "refused"
    out = subprocess.run([sys.executable, "-c", code, str(settings.data_root)], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "got"


def test_a_local_lock_whose_holder_died_is_taken_over(settings, capsys):
    path = settings.data_root / lock.LOCAL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"owner": "dead", "pid": 1}))
    with lock.held(settings) as got:
        assert not got                                     # touched just now: its holder is alive
    long_ago = time.time() - lock.STALE - 5
    os.utime(path, (long_ago, long_ago))
    with lock.held(settings) as got:
        assert got and json.loads(path.read_text())["owner"] != "dead"
    assert "lock.taken_over" in capsys.readouterr().out and not path.exists()
    assert not list(path.parent.glob(".lock.dead.*"))
    path.write_text("")                                    # what the old OS file lock left behind: empty, old
    os.utime(path, (long_ago, long_ago))
    with lock.held(settings) as got:
        assert got


def test_the_holder_keeps_its_local_lock_fresh(settings, monkeypatch):
    monkeypatch.setattr(lock, "HEARTBEAT", 0.05)
    path = settings.data_root / lock.LOCAL
    with lock.held(settings):
        long_ago = time.time() - lock.STALE - 5
        os.utime(path, (long_ago, long_ago))
        for _ in range(100):
            threading.Event().wait(0.02)
            if not lock._dead(path):
                break
        assert not lock._dead(path)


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
