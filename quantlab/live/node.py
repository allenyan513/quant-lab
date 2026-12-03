"""Paper trading nodes: one background Python process per strategy that trades it forward on simulated money (2026-12-03).

    ql paper start <name>      tick once now (opens the account, places the first orders), then spawn the node
    ql paper list / logs / stop

A node is a small loop that sleeps. Every `every` seconds it wakes, writes a heartbeat, and runs one **tick** in a child
process (`python -m quantlab.live.node tick <name>`):

    the data copy follows the master's newest version (mirror.ensure_fresh)
    T = the last day with data;  D = the trading day after it
    paper.step(settings, store, strategy, D): replay, write every day not stored yet (a laptop that slept catches up here),
                                              or "skipped" when T is stored already
    report.html for the account

A tick in a child process returns its memory when it ends (a replay can take gigabytes), and it loads main.py fresh, so
an edited strategy trades as a new segment from the next day on, its cash and positions kept (paper.step's rule).

Files, in <data>/paper/<name>/ next to the account (paper.py; that folder is local while paper.CLOUD is off):
    node.json    {"name", "pid", "every", "started_at", "heartbeat", "last_tick", "last_result", "stopped_at"}
    node.log     one line per tick and every start/stop; the tick's errors
    lock         held while a tick runs: one tick per strategy at a time
    stop         asks the node to stop (a file rather than a signal: the same on Windows); removed when it has
    report.html  the account on one page (quantlab/engine/report.py write_paper)

A node is "running" while its heartbeat is fresh: a node that was killed, or a laptop that restarted, shows "crashed"
(`ql paper start` resumes the same account). Nothing restarts a node by itself.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from quantlab.core.errors import QuantLabError

EVERY = 600                 # seconds between two ticks (ql paper start --every)
MIN_EVERY = 30
BEAT = 30                   # seconds between two heartbeats while the node sleeps
STALE_BEATS = 3             # a heartbeat older than max(every, BEAT) * 3 (+ a tick's run time) means the node is gone
TICK_TIMEOUT = 3600         # one tick may run this long before the node gives up on it
RUNNING, CRASHED, STOPPED, NEVER = "running", "crashed", "stopped", "never started"


class NodeError(QuantLabError):
    """A node can't start (already running, the first tick failed) or stop."""


def folder(settings, name: str) -> Path:
    from .paper import PREFIX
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
    STOPPED after `ql paper stop`; NEVER when no node was ever started for it."""
    state = read_state(settings, name)
    if not state:
        return NEVER
    if not state.get("pid"):
        return STOPPED
    every = max(int(state.get("every") or EVERY), BEAT)
    age = (now or time.time()) - float(state.get("heartbeat") or 0)
    busy = TICK_TIMEOUT if (folder(settings, name) / "lock").exists() else 0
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
    from .paper import PREFIX
    base = Path(settings.data_root) / PREFIX
    return sorted(d.name for d in base.iterdir() if (d / "node.json").is_file()) if base.is_dir() else []


def log(settings, name: str, message: str) -> None:
    d = folder(settings, name)
    d.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    with (d / "node.log").open("a", encoding="utf-8") as f:
        f.write(f"{stamp}  {message}\n")


# -- One tick --

@contextmanager
def _lock(settings, name: str):
    """One tick per strategy at a time: the lock file holds the pid of the process ticking; a lock left by a dead process is
    taken over."""
    path = folder(settings, name) / "lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                holder = int(path.read_text().strip() or 0)
            except (OSError, ValueError):
                holder = 0
            if holder and _alive(holder) is not False and holder != os.getpid():
                raise NodeError(f"{name} is trading already (process {holder}): try again when it is done") from None
            path.unlink(missing_ok=True)
    else:
        raise NodeError(f"could not take {path}")
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield
    finally:
        path.unlink(missing_ok=True)


def tick(settings, name: str) -> dict:
    """Trade every day that is due for one strategy, in this process: {"state", "detail", "latest"}. state: done (days
    written), skipped (nothing new: the next day's data isn't there yet), waiting (no data at all). Raises on a failure."""
    from quantlab.data import calendar as cal
    from quantlab.data import mirror
    from quantlab.data.store import Store, updated_through
    from quantlab.engine import registry, report, strategy_config

    from . import paper
    d = registry.STRATEGIES / name
    if not (d / "main.py").is_file():
        raise NodeError(f"no strategy {name!r} (strategies/{name}/main.py)")
    with _lock(settings, name):
        mirror.ensure_fresh(settings, log=lambda message: log(settings, name, message))
        store = Store(settings.data_root)
        last = updated_through(store)
        if last is None:
            return {"state": "waiting", "detail": "no data yet: uv run ql data pull", "latest": None}
        config = strategy_config.load(d)
        strategy = paper.PaperStrategy(name, d, registry.code_fingerprint(d) or "", dict(config.parameters))
        due = cal.next_session(last)
        state, detail = paper.step(settings, store, strategy, due)
        if state == "skipped":
            detail = f"nothing new: {last} is traded; waiting for its next day's data (orders fill at the {due} open)"
        account = paper.running(paper.read_accounts(settings.data_root, name))
        if account is not None:
            report.write_paper(settings.data_root, name, account["id"])
        index = paper.read_days(settings.data_root, name, account["id"]) if account else None
        return {"state": state, "detail": detail, "latest": (index or {}).get("latest")}


def tick_in_child(settings, name: str, timeout: int = TICK_TIMEOUT) -> dict:
    """tick() in a fresh Python process (its memory goes when it ends; main.py is loaded fresh). Its errors go to node.log;
    the result is its last line of output. {"state": "failed", "detail": ...} when it raised or timed out."""
    with (folder(settings, name) / "node.log").open("a", encoding="utf-8") as err:
        try:
            done = subprocess.run([sys.executable, "-m", "quantlab.live.node", "tick", name], stdout=subprocess.PIPE,
                                  stderr=err, stdin=subprocess.DEVNULL, text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return {"state": "failed", "detail": f"the tick took longer than {timeout} s and was stopped"}
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    if done.returncode == 0 and lines:
        return json.loads(lines[-1])
    detail = json.loads(lines[-1]).get("detail") if lines else f"exit {done.returncode}: see node.log"
    return {"state": "failed", "detail": detail}


# -- The node --

def run(settings, name: str, every: int = EVERY, sleep=time.sleep, clock=time.time) -> None:
    """The node's loop, until a stop file appears: tick, then sleep `every` seconds, looking for the stop file every second
    and writing a heartbeat every BEAT seconds.
    A failed tick is logged and tried again at the next wake-up."""
    d = folder(settings, name)
    (d / "stop").unlink(missing_ok=True)
    _write_state(settings, name, pid=os.getpid(), every=every, started_at=_now(), heartbeat=clock(), stopped_at=None)
    log(settings, name, f"node started (process {os.getpid()}, every {every} s)")
    try:
        while not (d / "stop").exists():
            result = tick_in_child(settings, name)
            _write_state(settings, name, last_tick=_now(), last_result=result, heartbeat=clock())
            log(settings, name, f"{result['state']}: {result['detail']}")
            wake, beat = clock() + every, clock()
            while clock() < wake and not (d / "stop").exists():
                sleep(min(1.0, max(0.0, wake - clock())))       # looks for the stop file every second
                if clock() - beat >= BEAT:
                    beat = clock()
                    _write_state(settings, name, heartbeat=beat)
    finally:
        (d / "stop").unlink(missing_ok=True)
        _write_state(settings, name, pid=None, stopped_at=_now())
        log(settings, name, "node stopped")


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
    with (d / "node.log").open("a", encoding="utf-8") as out:
        proc = subprocess.Popen([sys.executable, "-m", "quantlab.live.node", "run", name, "--every", str(every)],
                                stdout=out, stderr=out, **kw)
    _write_state(settings, name, pid=proc.pid, every=every, started_at=_now(), heartbeat=time.time(), stopped_at=None)
    return proc.pid


def stop(settings, name: str, wait: float = 120, sleep=time.sleep) -> bool:
    """Ask the node to stop and wait for it (a tick that is running finishes first). True when it has stopped within `wait`
    seconds; False when it is still finishing a tick (it stops right after). A crashed node is just marked stopped."""
    state = status(settings, name)
    if state in (STOPPED, NEVER):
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
    """python -m quantlab.live.node run <name> [--every 600] | tick <name>: what ql paper starts; not for people."""
    import argparse

    from quantlab.core import settings as settings_mod
    p = argparse.ArgumentParser(prog="python -m quantlab.live.node")
    p.add_argument("what", choices=["run", "tick"])
    p.add_argument("name")
    p.add_argument("--every", type=int, default=EVERY)
    args = p.parse_args(argv)
    settings = settings_mod.load()
    if args.what == "run":
        run(settings, args.name, args.every)
        return 0
    try:
        result = tick(settings, args.name)
    except Exception as e:  # noqa: BLE001 -- the parent reads one line: what went wrong, in a sentence
        print(json.dumps({"state": "failed", "detail": f"{type(e).__name__}: {e}"}), flush=True)
        raise
    print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
