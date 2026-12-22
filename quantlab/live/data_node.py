"""The data node: the one container that writes the data (Allen 2026-12-22). Live nodes only read it.

    ql data node start [--years N]     start it. With no data yet it runs the first load (hours; asked first), then keeps it up to date
    ql data node status / logs / stop
    ql live start <name>               starts it too, when the data is loaded and it is not running

What it does is what `ql data update` does (quantlab/jobs/setup.py), without anybody running it: a first load that was
stopped goes on where it stopped; afterwards, every trading day from UPDATE_AT, the update, its checks and the features. A
source that is late, a failed check, the network: said in its log, and tried again RETRY seconds later.

It writes under the same lock as `ql data update` (quantlab/data/lock.py), so running that by hand stays safe. It exists in local mode
only: in cloud mode the data node is the owner's Cloud Run service, and this machine only holds a copy.

Files, in <data>/node/:
    node.json    {"pid", "years", "started_at", "heartbeat", "doing", "through", "waiting", "stopped_at"}
    node.log     one line per step, UTC, as a live node's log
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
from datetime import UTC, date, datetime
from datetime import time as clock_time
from pathlib import Path

from quantlab.core import NY
from quantlab.core import settings as settings_mod
from quantlab.core.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.data import calendar as cal
from quantlab.data.store import Store, updated_through

from . import docker

HOME = "node"                        # <data>/node/
UPDATE_AT = clock_time(18, 30)       # New York. The closes are there from 16:30; the owner's cloud pipeline starts at 17:00 with the same
                                     # FMP key and takes about 40 minutes, and the two together would pass the key's limit
EVERY = 600                          # seconds between two looks
RETRY = 1800                         # after a try that did not work
BEAT = 30                            # seconds between two heartbeats, also in the middle of a load
STALE = 180                          # no heartbeat for this long: it is gone
RUNNING, CRASHED, STOPPED, NEVER = "running", "crashed", "stopped", "never started"
INSIDE = 1                           # the pid a node has in its container


def folder(settings) -> Path:
    return Path(settings.data_root) / HOME


def read_state(settings) -> dict:
    try:
        return json.loads((folder(settings) / "node.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def status(settings, now: float | None = None) -> str:
    """RUNNING while its heartbeat is fresh, CRASHED when it should be there and went quiet, STOPPED, or NEVER."""
    state = read_state(settings)
    if not state:
        return NEVER
    if not state.get("pid"):
        return STOPPED
    return RUNNING if (now or time.time()) - float(state.get("heartbeat") or 0) <= STALE else CRASHED


def due(now: datetime | None = None) -> date:
    """The trading day the data should reach by now: today's from UPDATE_AT on, before that the one before it."""
    from quantlab.data.load import last_settled_session  # lazy: loads pandas
    now = (now or datetime.now(NY)).astimezone(NY)
    day = last_settled_session(now)
    return cal.prev_session(day) if day == now.date() and now.time() < UPDATE_AT else day


def log(settings, message: str) -> None:
    folder(settings).mkdir(parents=True, exist_ok=True)
    with (folder(settings) / "node.log").open("a", encoding="utf-8") as f:
        f.write(f"{_now()}  {message.strip()}\n")


# -- The node --

def step(settings, years: float | None, say, doing=lambda what: None) -> str:
    """Do what is due now. -> "" when the data is where it should be, else why it is not (also said). Never raises for a
    failure that may pass. years: the history of a first load; None: no data is left alone, a person asks for those hours."""
    from quantlab.data.ingest import french  # lazy: loads pandas
    from quantlab.jobs import setup  # lazy: loads pandas
    try:
        state = setup.state(settings)
        if state == "fake":
            return _said(say, "data/ holds the fake data: move it away, then start the data node again")
        if state == "first" and not years:
            return _said(say, "no data yet: uv run ql data node start asks how much history to load")
        if state in ("first", "resume"):
            doing("first load")
            setup.first_load(settings, years or setup.DEFAULT_YEARS, french_get=french.download, log=say)
        day = due()
        if not setup.behind(settings, day):
            return ""
        doing(f"updating to {day}")
        say(f"the data ends {updated_through(Store(settings.data_root))}: updating it to {day}")
        setup.catch_up(settings, day, log=say)
        say(f"updated to {day}")
        return ""
    except DataNotReady as e:
        why = f"the data source doesn't have the close yet ({e})"
    except DataCheckFailed as e:
        why = f"a data check failed, nothing was written ({e}): uv run ql admin data blocked says what to do"
    except QuantLabError as e:                    # another job holds the lock, no key, the source refused
        why = f"{e}" + (f" ({e.fix})" if e.fix else "")
    except Exception as e:  # noqa: BLE001 -- the network, the disk: said, and tried again
        why = f"{type(e).__name__}: {e}"
    return _said(say, f"{why}; tried again in {RETRY // 60} minutes")


def _said(say, why: str) -> str:
    say(why)
    return why


class _State:
    """node.json, written by the loop and by the heartbeat's thread."""

    def __init__(self, settings, **first):
        self.path, self.body, self.lock = folder(settings) / "node.json", first, threading.Lock()

    def write(self, **changes) -> None:
        with self.lock:
            self.body.update(changes, heartbeat=time.time())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.body, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)


def run(settings, years: float | None = None, sleep=time.sleep) -> None:
    """The node's loop, until the process is told to end (SystemExit: main). The heartbeat has a thread of its own, because a first load
    takes hours."""
    def say(message: str) -> None:
        log(settings, message)

    state, over = _State(settings, pid=os.getpid(), years=years, started_at=_now(), stopped_at=None, doing=None, waiting=None), threading.Event()
    state.write()

    def beat() -> None:
        while not over.wait(BEAT):
            state.write()
    thread = threading.Thread(target=beat, name="data-node-heartbeat", daemon=True)
    thread.start()
    say("data node started")
    try:
        while True:
            why = step(settings, years, say, lambda what: state.write(doing=what))
            state.write(doing=None, waiting=why or None, through=_through(settings))
            sleep(RETRY if why else EVERY)
    finally:
        over.set()
        thread.join(5)
        state.write(pid=None, doing=None, stopped_at=_now())
        say("data node stopped")


def _through(settings) -> str | None:
    if not (Path(settings.data_root) / "CURRENT").exists():
        return None
    day = updated_through(Store(settings.data_root))
    return day.isoformat() if day else None


# -- Its container --

def start(settings, years: float | None = None) -> str:
    """Start the data node's container, in place of any it left. Returns the container's name."""
    from quantlab.jobs import setup  # lazy: loads pandas
    setup.check_own_data(settings)
    folder(settings).mkdir(parents=True, exist_ok=True)
    docker.build()
    docker.stop_data_node()                       # before node.json is written: the one there writes it as it ends
    state = _State(settings, pid=INSIDE, years=years, started_at=_now(), stopped_at=None, doing=None, waiting=None)
    state.write()                                 # from here on the file is the container's
    try:
        return docker.run_data_node(settings, years)
    except BaseException:
        state.write(pid=None, stopped_at=_now())
        raise


def ensure(settings) -> bool:
    """Start it for a live node, which only reads: when this machine has its own, loaded data and nothing keeps it up to
    date. True when it was started now. Data a person must ask for (none yet, the fake data) is left alone."""
    from quantlab.jobs import setup  # lazy: loads pandas
    if settings.cloud or status(settings) == RUNNING or setup.state(settings) not in ("catch_up", "resume"):
        return False
    start(settings)
    return True


def stop(settings) -> bool:
    """Stop it and remove its container. What it was writing is dropped, or goes on at the next start. False: there was none."""
    there = docker.stop_data_node()
    state = read_state(settings)
    if state.get("pid"):                          # it was killed before it could say so, or had died
        _State(settings, **{**state, "pid": None, "doing": None, "stopped_at": _now()}).write()
    return there


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _end(*_) -> None:
    raise SystemExit(0)                           # as Ctrl-C does to ql data update: a commit in progress is dropped, the lock released


def main(argv: list[str] | None = None) -> int:
    """python -m quantlab.live.data_node run [--years N]: what the container runs (docker.py). Not for people."""
    p = argparse.ArgumentParser(prog="python -m quantlab.live.data_node")
    p.add_argument("what", choices=["run"])
    p.add_argument("--years", type=float, default=None)
    args = p.parse_args(argv)
    signal.signal(signal.SIGTERM, _end)
    run(settings_mod.load(), args.years)
    return 0


if __name__ == "__main__":
    sys.exit(main())
