"""The pipeline lock: only one writer of the data at a time (the daily pipeline, an update, a rollback). 2026-12-14, replacing
the Postgres advisory lock (QuantLab keeps no database).

    with lock.held(settings) as got:
        if not got: ...            # someone else is writing

- No master copy (an ordinary local data directory): the file <data>/.lock, created only if it is not there and deleted on
  release. Its holder touches it every HEARTBEAT seconds; one not touched for STALE seconds belongs to a process that died
  and is taken over. Until 2026-12-21 it was an OS file lock (flock), which the system releases at once when the process
  ends; but a live node is a container, and Docker Desktop's shared folders keep such a lock to the one container that took
  it (measured: two containers, and a container and the laptop, all got it together). A file that exists is seen by all.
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
LOCAL = ".lock"              # the local lock file, in the data directory
FREE = "free"
HEARTBEAT = 60.0             # the holder rewrites the lock object this often
STALE = 300.0                # not rewritten (or, locally, touched) for this long: its holder is dead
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
    path, me = root / LOCAL, secrets.token_hex(8)
    got = _take(path, me)
    while not got and wait:
        time.sleep(WAIT_STEP)
        got = _take(path, me)
    stop = threading.Event()
    beat = None
    if got:
        def run():
            while not stop.wait(HEARTBEAT):
                if _owner(path) != me:
                    log("lock.lost", severity="WARNING", owner=me)
                    return
                os.utime(path)
        beat = threading.Thread(target=run, name="data-lock-heartbeat", daemon=True)
        beat.start()
    try:
        yield got
    finally:
        stop.set()
        if beat is not None:
            beat.join(timeout=30)
        if got:
            if _owner(path) == me:
                path.unlink(missing_ok=True)
            else:
                log("lock.lost_before_release", severity="WARNING", owner=me)


def _take(path: Path, me: str) -> bool:
    """Create the lock file if it is not there. One whose holder died (not touched for STALE seconds) is moved away first:
    a rename happens once, so of two takers that both saw it dead only one goes on."""
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            if not _dead(path):
                return False
            away = path.with_name(f"{path.name}.dead.{me}")
            try:
                os.rename(path, away)
            except FileNotFoundError:                 # another taker moved it first
                return False
            if not _dead(away):                       # it was taken over between our look and our rename: give it back
                try:
                    os.link(away, path)
                except OSError:
                    log("lock.conflict", severity="WARNING", owner=me)
                away.unlink(missing_ok=True)
                return False
            log("lock.taken_over", severity="WARNING", previous=_owner(away) or "?")
            away.unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"owner": me, "host": socket.gethostname(), "pid": os.getpid(), "at": datetime.now(UTC).isoformat()}))
        return True
    return False


def _dead(path: Path) -> bool:
    """Not touched for STALE seconds: its holder is gone (a live one touches it every HEARTBEAT seconds)."""
    try:
        return time.time() - path.stat().st_mtime > STALE
    except FileNotFoundError:
        return False


def _owner(path: Path) -> str | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))["owner"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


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
