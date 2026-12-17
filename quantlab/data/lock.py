"""The pipeline lock: only one writer of the data at a time (the daily pipeline, an update, a rollback). 2026-12-14, replacing
the Postgres advisory lock (QuantLab keeps no database).

    with lock.held(settings) as got:
        if not got: ...            # someone else is writing

- No master copy (an ordinary local data directory): an OS file lock on <data>/.lock. The OS releases it when the process ends,
  however it ends.
- A master copy (QUANTLAB_DATA_ORIGIN, quantlab/data/mirror.py): a lock object locks/pipeline in the master, so the cloud service
  and a laptop that writes the bucket exclude each other. It is created only if absent and changed only by a conditional swap
  (sync.Remote.write(overwrite=False) and swap), so two takers can't both win. The holder rewrites it every HEARTBEAT seconds;
  one not rewritten for STALE seconds belongs to a process that died (instance stopped, request cut off) and may be taken over.
  Released by swapping in FREE.
"""
import json
import os
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from quantlab.core.errors import StoreConflict
from quantlab.core.log import log

from . import mirror, sync

LOCK_REL = "locks/pipeline"
FREE = "free"
HEARTBEAT = 60.0             # the holder rewrites the lock object this often
STALE = 300.0                # not rewritten for this long: its holder is dead
WAIT_STEP = 5.0              # wait=True: try again this often


@contextmanager
def held(settings, wait: bool = False) -> Iterator[bool]:
    """Yields whether the lock was taken. wait=False: don't wait for it; wait=True: wait until it is taken."""
    if mirror.enabled(settings):
        with _remote(sync.remote_of(settings.data_origin), wait) as got:
            yield got
    else:
        with _local(Path(settings.data_root), wait) as got:
            yield got


@contextmanager
def _local(root: Path, wait: bool) -> Iterator[bool]:
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".lock", "a+") as f:
        got = _flock(f, wait)
        try:
            yield got
        finally:
            if got:
                _funlock(f)


if os.name == "nt":                                   # Windows has no fcntl
    import msvcrt

    def _flock(f, wait: bool) -> bool:
        while True:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                if not wait:
                    return False
                time.sleep(WAIT_STEP)

    def _funlock(f) -> None:
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _flock(f, wait: bool) -> bool:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            return True
        except BlockingIOError:
            return False

    def _funlock(f) -> None:
        fcntl.flock(f, fcntl.LOCK_UN)


class _Holder:
    """The lock object's content we last wrote; the heartbeat replaces it, release swaps in FREE."""

    def __init__(self, remote):
        self.remote, self.me, self.last = remote, secrets.token_hex(8), None

    def body(self) -> str:
        return json.dumps({"owner": self.me, "host": socket.gethostname(), "at": datetime.now(UTC).isoformat()})

    def take(self) -> bool:
        text = self.body()
        try:
            self.remote.write(LOCK_REL, text.encode(), overwrite=False)      # absent: created, ours
            self.last = text
            return True
        except FileExistsError:
            pass
        now = self.remote.read(LOCK_REL).decode().strip()
        if now != FREE and not _stale(now):
            return False
        try:
            self.remote.swap(LOCK_REL, text.encode(), expect=now)
        except StoreConflict:                                                   # someone else took it first
            return False
        if now != FREE:
            log("lock.taken_over", severity="WARNING", previous=now)
        self.last = text
        return True

    def beat(self) -> bool:
        text = self.body()
        try:
            self.remote.swap(LOCK_REL, text.encode(), expect=self.last)
        except StoreConflict:
            log("lock.lost", severity="WARNING", owner=self.me)
            return False
        self.last = text
        return True

    def release(self) -> None:
        try:
            self.remote.swap(LOCK_REL, FREE.encode(), expect=self.last)
        except StoreConflict:
            log("lock.lost_before_release", severity="WARNING", owner=self.me)


def _stale(text: str) -> bool:
    try:
        at = datetime.fromisoformat(json.loads(text)["at"])
    except (ValueError, KeyError, TypeError):
        return True                                   # not a lock we understand: treat as dead
    return (datetime.now(UTC) - at).total_seconds() > STALE


@contextmanager
def _remote(remote, wait: bool) -> Iterator[bool]:
    h = _Holder(remote)
    got = h.take()
    while not got and wait:
        time.sleep(WAIT_STEP)
        got = h.take()
    stop = threading.Event()
    beat = None
    if got:
        def run():
            while not stop.wait(HEARTBEAT):
                if not h.beat():
                    return
        beat = threading.Thread(target=run, name="pipeline-lock-heartbeat", daemon=True)
        beat.start()
    try:
        yield got
    finally:
        stop.set()
        if beat is not None:
            beat.join(timeout=30)
        if got:
            h.release()
