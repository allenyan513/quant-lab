"""Paper trading nodes: one background Python process per strategy that trades it forward on simulated money (2026-12-03).

    ql paper start <name>      start the node; it opens the account (or carries it on) and places the first orders
    ql paper list / logs / stop

A node is a long-lived process that **keeps the strategy in memory** (2026-12-20; a paper.Trader, which holds an
engine/api.LiveSession), as QuantConnect keeps a live algorithm. It sleeps, and every `every` seconds it wakes, writes a
heartbeat, and runs one **tick**:

    the data copy follows the master's newest version (mirror.ensure_fresh)
    T = the last day with data
    trader.tick(store, strategy, T): the strategy moves forward one day for every day the data has and the account has not
                                     (a laptop that slept catches up here, day by day), or "skipped" when T is traded already
    report.html for the account

What ends the strategy's time in memory, and what follows:
    the code or its parameters changed   the tick sees the new fingerprint and starts the strategy again in this process:
                                         the account goes on, a new segment is recorded (paper.py)
    ql paper stop, a restart, a kill     `ql paper start` starts it again from the stored account
    the strategy fails                   it raised, can't be loaded, its folder is gone, or it called quit(): the node stops,
                                         "failed" with the reason (as QuantConnect stops an algorithm on a runtime error);
                                         fix it and `ql paper start`
    anything else fails                  (the data copy, a full disk) logged, and tried again at the next wake-up
The engine's own code is loaded once: after updating QuantLab, stop and start the node (its log says so when it sees it).

Files, in <data>/paper/<name>/ next to the account (paper.py):
    node.json    {"name", "pid", "every", "started_at", "heartbeat", "ticking", "last_tick", "last_result", "stopped_at", "failed"}
    node.log     one line per tick and every start/stop; the tick's errors
    stop         asks the node to stop (a file rather than a signal: the same on Windows); removed when it has
    report.html  the account on one page (quantlab/engine/report.py write_paper)

A node is "running" while its heartbeat is fresh: a node that was killed, or a laptop that restarted, shows "crashed"
(`ql paper start` resumes the same account). Nothing restarts a node by itself.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

from quantlab.core import settings as settings_mod
from quantlab.core.errors import QuantLabError
from quantlab.data import calendar as cal
from quantlab.data import mirror
from quantlab.data.store import Store, updated_through
from quantlab.engine import registry, report, strategy_config

from . import paper
from .paper import PREFIX

EVERY = 600                 # seconds between two ticks (ql paper start --every)
MIN_EVERY = 30
BEAT = 30                   # seconds between two heartbeats while the node sleeps
STALE_BEATS = 3             # a heartbeat older than max(every, BEAT) * 3 (+ a tick's run time) means the node is gone
TICK_TIMEOUT = 3600         # a tick may run this long with no heartbeat (the first one warms up, and may train) before the node counts as gone
FIRST_WAIT = 1800           # ql paper start waits this long for the node's first tick before it returns anyway
RUNNING, CRASHED, STOPPED, FAILED, NEVER = "running", "crashed", "stopped", "failed", "never started"


class NodeError(QuantLabError):
    """A node can't start (already running) or go on (its strategy's folder is gone)."""


def folder(settings, name: str) -> Path:
    return Path(settings.data_root) / PREFIX / name


def parse_every(text: str) -> int:
    """'10m', '90s', '1h' or plain seconds -> seconds (at least MIN_EVERY)."""
    text = str(text).strip().lower()
    unit = {"s": 1, "m": 60, "h": 3600}.get(text[-1:], None)
    try:
        seconds = int(float(text[:-1]) * unit) if unit else int(text)
    except ValueError:
        raise ValueError(f"{text!r} is not a duration: e.g. 10m, 90s, 1h") from None
    if seconds < MIN_EVERY:
        raise ValueError(f"every {seconds} s is too often: at least {MIN_EVERY} s")
    return seconds


# -- State --

def read_state(settings, name: str) -> dict:
    f = folder(settings, name) / "node.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(settings, name: str, **changes) -> dict:
    d = folder(settings, name)
    d.mkdir(parents=True, exist_ok=True)
    state = {**read_state(settings, name), "name": name, **changes}
    tmp = d / "node.json.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(d / "node.json")                      # whole file or nothing: `ql paper list` may read it at any moment
    return state


def status(settings, name: str, now: float | None = None) -> str:
    """RUNNING while the node's heartbeat is fresh; CRASHED when it has a pid but went quiet (killed, laptop restarted);
    STOPPED after `ql paper stop`; FAILED when it stopped because its strategy failed; NEVER when no node was ever started."""
    state = read_state(settings, name)
    if not state:
        return NEVER
    if not state.get("pid"):
        return FAILED if state.get("failed") else STOPPED
    every = max(int(state.get("every") or EVERY), BEAT)
    age = (now or time.time()) - float(state.get("heartbeat") or 0)
    busy = TICK_TIMEOUT if state.get("ticking") else 0
    return RUNNING if age <= every * STALE_BEATS + busy and _alive(int(state["pid"])) is not False else CRASHED


def _alive(pid: int) -> bool | None:
    """Whether the process exists: None when it can't be told (Windows: os.kill would end it), then the heartbeat decides."""
    if os.name == "nt":
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def nodes(settings) -> list[str]:
    """Every strategy with a node folder under <data>/paper/, by name."""
    base = Path(settings.data_root) / PREFIX
    return sorted(d.name for d in base.iterdir() if (d / "node.json").is_file()) if base.is_dir() else []


def log(settings, name: str, message: str) -> None:
    d = folder(settings, name)
    d.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    with (d / "node.log").open("a", encoding="utf-8") as f:
        f.write(f"{stamp}  {message}\n")


# -- One tick --

def tick(settings, name: str, trader: paper.Trader) -> dict:
    """Trade every day that is due for one strategy, with the trader the node holds: {"state", "detail", "latest"}. state: done
    (days written), skipped (nothing new: the next day's data isn't there yet), waiting (no data at all). Raises on a failure:
    NodeError or paper.PaperError when the strategy can't go on."""
    d = registry.STRATEGIES / name
    if not (d / "main.py").is_file():
        raise NodeError(f"no strategy {name!r} (strategies/{name}/main.py)")
    mirror.ensure_fresh(settings, log=lambda message: log(settings, name, message))
    store = Store(settings.data_root)
    last = updated_through(store)
    if last is None:
        return {"state": "waiting", "detail": "no data yet: uv run ql data update", "latest": None}
    config = strategy_config.load(d)
    strategy = paper.PaperStrategy(name, d, registry.code_fingerprint(d) or "", dict(config.parameters))
    state, detail = trader.tick(store, strategy, last)
    if state == "skipped":
        note = detail.partition("; ")[2]
        detail = (f"nothing new: {last} is traded; waiting for its next day's data (orders fill at the "
                  f"{cal.next_session(last)} open)" + (f"; {note}" if note else ""))
    account = paper.running(paper.read_accounts(settings.data_root, name))
    if account is not None:
        report.write_paper(settings.data_root, name, account["id"])
    index = paper.read_days(settings.data_root, name, account["id"]) if account else None
    return {"state": state, "detail": detail, "latest": (index or {}).get("latest")}


# -- The node --

def run(settings, name: str, every: int = EVERY, sleep=time.sleep, clock=time.time) -> None:
    """The node's loop, until a stop file appears or the strategy fails: tick, then sleep `every` seconds, looking for the
    stop file every second and writing a heartbeat every BEAT seconds. The trader (and the strategy in it) lives as long as
    the loop. Any other failed tick is logged and tried again at the next wake-up."""
    d = folder(settings, name)
    other = read_state(settings, name).get("pid")
    if other and other != os.getpid() and _alive(int(other)) and status(settings, name) == RUNNING:
        log(settings, name, f"not started: process {other} is this strategy's node already")
        return
    (d / "stop").unlink(missing_ok=True)
    _write_state(settings, name, pid=os.getpid(), every=every, started_at=_now(), heartbeat=clock(), stopped_at=None,
                 failed=None, ticking=None)
    log(settings, name, f"node started (process {os.getpid()}, every {every} s)")
    engine, said = registry.engine_fingerprint(), False
    trader, failed = paper.Trader(settings), None
    try:
        while not (d / "stop").exists():
            _write_state(settings, name, ticking=_now(), heartbeat=clock())
            try:
                result = tick(settings, name, trader)
            except (paper.PaperError, NodeError) as e:
                failed = str(e)
                result = {"state": "failed", "detail": failed}
            except Exception as e:  # noqa: BLE001 -- not the strategy's doing (the data copy, a disk): said, and tried again
                result = {"state": "failed", "detail": f"{type(e).__name__}: {e} (tried again at the next wake-up)"}
                log(settings, name, traceback.format_exc().rstrip())
            _write_state(settings, name, last_tick=_now(), last_result=result, heartbeat=clock(), ticking=None, failed=failed)
            log(settings, name, f"{result['state']}: {result['detail']}")
            if failed:
                break
            if not said and registry.engine_fingerprint() != engine:
                said = True
                log(settings, name, f"QuantLab's engine changed on disk: this node still runs the one it started with. "
                                    f"To use the new one: uv run ql paper stop {name}, then start it again")
            wake, beat = clock() + every, clock()
            while clock() < wake and not (d / "stop").exists():
                sleep(min(1.0, max(0.0, wake - clock())))       # looks for the stop file every second
                if clock() - beat >= BEAT:
                    beat = clock()
                    _write_state(settings, name, heartbeat=beat)
    finally:
        try:
            trader.close()
        except Exception:  # noqa: BLE001 -- the strategy's on_end_of_algorithm raised: the node still stops, and says so
            log(settings, name, traceback.format_exc().rstrip())
        (d / "stop").unlink(missing_ok=True)
        _write_state(settings, name, pid=None, stopped_at=_now(), failed=failed, ticking=None)
        log(settings, name, "node stopped: the strategy failed; fix it, then uv run ql paper start " + name if failed else "node stopped")


def spawn(settings, name: str, every: int = EVERY) -> int:
    """Start the node as a detached background process (it outlives the terminal); returns its pid. Refuses a second node."""
    if status(settings, name) == RUNNING:
        raise NodeError(f"{name} has a node running already (process {read_state(settings, name).get('pid')})")
    d = folder(settings, name)
    d.mkdir(parents=True, exist_ok=True)
    kw: dict = {"stdin": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True              # its own session: closing the terminal doesn't end it
    _write_state(settings, name, failed=None, last_tick=None, last_result=None)     # before it starts: it writes these itself
    with (d / "node.log").open("a", encoding="utf-8") as out:
        proc = subprocess.Popen([sys.executable, "-m", "quantlab.live.node", "run", name, "--every", str(every)],
                                stdout=out, stderr=out, **kw)
    _write_state(settings, name, pid=proc.pid, every=every, started_at=_now(), heartbeat=time.time(), stopped_at=None)
    return proc.pid


def first_result(settings, name: str, wait: float = FIRST_WAIT, sleep=time.sleep) -> dict | None:
    """What the node spawned just now did in its first tick (`ql paper start` shows it): its last_result, once it has one.
    None when it has none after `wait` seconds (a long warm-up or training: it goes on in the background), or it is gone."""
    waited = 0.0
    while waited < wait:
        state = read_state(settings, name)
        if state.get("last_result"):
            return state["last_result"]
        if status(settings, name) != RUNNING:
            return None
        sleep(0.5)
        waited += 0.5
    return None


def stop(settings, name: str, wait: float = 120, sleep=time.sleep) -> bool:
    """Ask the node to stop and wait for it (a tick that is running finishes first). True when it has stopped within `wait`
    seconds; False when it is still finishing a tick (it stops right after). A crashed node is just marked stopped."""
    state = status(settings, name)
    if state in (STOPPED, FAILED, NEVER):
        return True
    if state == CRASHED:
        _write_state(settings, name, pid=None, stopped_at=_now())
        log(settings, name, "marked stopped (the node had gone: killed, or the laptop restarted)")
        return True
    (folder(settings, name) / "stop").touch()
    waited = 0.0
    while waited < wait:
        if not read_state(settings, name).get("pid"):
            return True
        sleep(1)
        waited += 1
    return False


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str] | None = None) -> int:
    """python -m quantlab.live.node run <name> [--every 600]: what ql paper start starts; not for people."""

    p = argparse.ArgumentParser(prog="python -m quantlab.live.node")
    p.add_argument("what", choices=["run"])
    p.add_argument("name")
    p.add_argument("--every", type=int, default=EVERY)
    args = p.parse_args(argv)
    run(settings_mod.load(), args.name, args.every)
    return 0


if __name__ == "__main__":
    sys.exit(main())
