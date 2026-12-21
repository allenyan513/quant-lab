"""Live nodes: one background Python process per strategy and broker, that trades the strategy forward (2026-12-03).

    ql live start <name> [--broker sim|ibkr]    start the node; it opens the account (or carries it on) and places the first orders
    ql live list / logs / stop

The broker is "sim" (simulated money: paper.Trader) or "ibkr" (an IBKR paper account through IB Gateway: trade.Trader, which
also sends the orders). One strategy can have a node on each. Before 2026-12-21 these were two commands, `ql paper` and `ql live`.

A node is a long-lived process that **keeps the strategy in memory** (2026-12-20; a Trader, which holds an
engine/api.LiveSession), as QuantConnect keeps a live algorithm. It sleeps, and every `every` seconds it wakes, writes a
heartbeat, brings the data up to date (2026-12-21), and runs one **tick**:

    follow(): when the data is behind the last close, what `ql data update` does (nobody has to run it every evening);
              a source that doesn't have the close yet, a failed check or another job writing the data is said in the log
              and tried again DATA_RETRY seconds later, and the tick goes on with the data there is
    the data copy follows the master's newest version (mirror.ensure_fresh)
    T = the last day with data
    trader.tick(store, strategy, T): the strategy moves forward one day for every day the data has and the account has not
                                     (a laptop that slept catches up here, day by day), or "skipped" when T is traded already
    report.html for the account

What ends the strategy's time in memory, and what follows:
    the code or its parameters changed   the tick sees the new fingerprint and starts the strategy again in this process:
                                         the account goes on, a new segment is recorded (paper.py)
    ql live stop, a restart, a kill      `ql live start` starts it again from the stored account
    the strategy fails                   it raised, can't be loaded, its folder is gone, or it called quit(): the node stops,
                                         "failed" with the reason (as QuantConnect stops an algorithm on a runtime error);
                                         fix it and `ql live start`
    anything else fails                  (the data copy, a full disk, IB Gateway closed) logged, and tried again at the next wake-up
The engine's own code is loaded once: after updating QuantLab, stop and start the node (its log says so when it sees it).

Files, in <data>/live/<name>/<broker>/ next to the account (paper.py):
    node.json    {"name", "broker", "pid", "port", "every", "started_at", "heartbeat", "ticking", "last_tick", "last_result", "stopped_at", "failed"}
    node.log     one line per tick and every start/stop; the tick's errors
    stop         asks the node to stop (a file rather than a signal: the same on Windows); removed when it has
    report.html  the account on one page (quantlab/engine/report.py write_paper)

While it runs, a node answers questions about itself over HTTP, read-only, on 127.0.0.1:<port> (api.py: /health, /status,
/account, /orders, /fills, /days, /logs; 2026-12-21). The port is its own, kept in node.json, from 8701 up.

A node is "running" while its heartbeat is fresh: a node that was killed, or a laptop that restarted, shows "crashed"
(`ql live start` resumes the same account). resume() starts every crashed node again as it was started; with
`ql autostart on` the operating system runs it at login and every few minutes (autostart.py), else nothing restarts a node.
"""
from __future__ import annotations

import argparse
import functools
import json
import os
import socket
import subprocess
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

from quantlab.core import settings as settings_mod
from quantlab.core.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.data import calendar as cal
from quantlab.data import mirror
from quantlab.data.store import Store, updated_through
from quantlab.engine import registry, report, strategy_config

from . import paper, trade
from .ibkr import LiveError
from .paper import SIM
from .trade import IBKR

BROKERS = (SIM, IBKR)

EVERY = 600                 # seconds between two ticks (ql live start --every)
MIN_EVERY = 30
BEAT = 30                   # seconds between two heartbeats while the node sleeps
STALE_BEATS = 3             # a heartbeat older than max(every, BEAT) * 3 (+ a tick's run time) means the node is gone
TICK_TIMEOUT = 3600         # a tick may run this long with no heartbeat (the first one warms up, and may train) before the node counts as gone
FIRST_WAIT = 1800           # ql live start waits this long for the node's first tick before it returns anyway
FIRST_PORT, PORTS = 8701, 200   # a node's API port: the first free one from 8701 (api.py)
DATA_RETRY = 1800           # after a data update that did not get the close: seconds before the node asks the source again
RUNNING, CRASHED, STOPPED, FAILED, NEVER = "running", "crashed", "stopped", "failed", "never started"


class NodeError(QuantLabError):
    """A node can't start (already running) or go on (its strategy's folder is gone)."""


# broker, everywhere below: "sim" (the default), or "ibkr", whose trader is trade.Trader. A node is one (name, broker).

def folder(settings, name: str, broker: str = SIM) -> Path:
    return Path(settings.data_root) / paper.home(name, broker)


def flag(broker: str) -> str:
    """What a command needs after the name to mean this node: nothing for sim, the default."""
    return "" if broker == SIM else f" --broker {broker}"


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

def read_state(settings, name: str, broker: str = SIM) -> dict:
    f = folder(settings, name, broker=broker) / "node.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(settings, name: str, broker: str = SIM, /, **changes) -> dict:
    d = folder(settings, name, broker=broker)
    d.mkdir(parents=True, exist_ok=True)
    state = {**read_state(settings, name, broker=broker), "name": name, "broker": broker, **changes}
    tmp = d / "node.json.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(d / "node.json")                      # whole file or nothing: `ql live list` may read it at any moment
    return state


def status(settings, name: str, now: float | None = None, broker: str = SIM) -> str:
    """RUNNING while the node's heartbeat is fresh; CRASHED when it has a pid but went quiet (killed, laptop restarted);
    STOPPED after `ql live stop`; FAILED when it stopped because its strategy failed; NEVER when no node was ever started."""
    state = read_state(settings, name, broker=broker)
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


def nodes(settings) -> list[tuple[str, str]]:
    """Every node there is a folder for under <data>/live/: [(name, broker)], by name then broker."""
    base = Path(settings.data_root) / paper.HOME
    return sorted((f.parent.parent.name, f.parent.name) for f in base.glob("*/*/node.json") if f.parent.name in BROKERS)


def log(settings, name: str, message: str, broker: str = SIM) -> None:
    d = folder(settings, name, broker=broker)
    d.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    with (d / "node.log").open("a", encoding="utf-8") as f:
        f.write(f"{stamp}  {message}\n")


def free_port(settings, name: str, broker: str = SIM) -> int:
    """The port for this node's API: the one it had (node.json), else the first from FIRST_PORT that no other node has
    recorded; in both cases only if nothing is listening on it now."""
    def free(port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            # as the server binds it: a port this node just let go of is free at once, one somebody listens on is not
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                return False
        return True
    mine = read_state(settings, name, broker=broker).get("port")
    taken = {read_state(settings, n, broker=b).get("port") for n, b in nodes(settings) if (n, b) != (name, broker)}
    for port in [*([int(mine)] if mine else []), *range(FIRST_PORT, FIRST_PORT + PORTS)]:
        if port not in taken and free(port):
            return port
    raise NodeError(f"no free port for {name}'s API between {FIRST_PORT} and {FIRST_PORT + PORTS - 1}")


# -- One tick --

def follow(settings, say) -> str:
    """Bring the data up to the last close when it is behind: what `ql data update` does once the data is loaded
    (jobs/setup.py catch_up, under the same lock, so of several nodes one updates and the others find it done).
    -> "" when the data is there, else why it is not yet (also said in the log). Never raises: a node goes on with the data
    it has. Data that a person must start (nothing loaded, a first load stopped midway, the fake data) is left alone."""
    from quantlab.data.load import last_settled_session  # lazy: loads pandas
    from quantlab.jobs import setup  # lazy: loads pandas
    due = last_settled_session()
    try:
        if setup.state(settings) != "catch_up":
            return ""
        mirror.ensure_fresh(settings, log=say)    # a copy of a master: what the master has already is not fetched again
        have = updated_through(Store(settings.data_root))
        if have is None or have >= due:
            return ""
        say(f"the data ends {have}: updating it to {due}")
        setup.catch_up(settings, due, log=lambda message: say(f"  {message}"))
        return ""
    except DataNotReady as e:
        why = f"the data source doesn't have {due}'s close yet ({e})"
    except DataCheckFailed as e:
        why = f"a data check failed, so {due} was not written ({e}): uv run ql data review, then uv run ql data update"
    except QuantLabError as e:                    # another job holds the lock, no key, the source refused
        why = f"the data was not updated to {due}: {e}" + (f" ({e.fix})" if e.fix else "")
    except Exception as e:  # noqa: BLE001 -- the network, the disk: said, and tried again
        why = f"the data was not updated to {due}: {type(e).__name__}: {e}"
    say(f"{why}; asked again in {DATA_RETRY // 60} minutes")
    return why


def tick(settings, name: str, trader: paper.Trader) -> dict:
    """Trade every day that is due for one strategy, with the trader the node holds: {"state", "detail", "latest"}. state: done
    (days written), skipped (nothing new: the next day's data isn't there yet), waiting (no data at all). Raises on a failure:
    NodeError or paper.PaperError when the strategy can't go on."""
    d = registry.STRATEGIES / name
    if not (d / "main.py").is_file():
        raise NodeError(f"no strategy {name!r} (strategies/{name}/main.py)")
    broker = trader.broker
    mirror.ensure_fresh(settings, log=lambda message: log(settings, name, message, broker))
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
    account = paper.running(paper.read_accounts(settings.data_root, name, broker))
    if account is not None:
        report.write_paper(settings.data_root, name, account["id"], broker)
    index = paper.read_days(settings.data_root, name, account["id"], broker) if account else None
    return {"state": state, "detail": detail, "latest": (index or {}).get("latest")}


# -- The node --

def run(settings, name: str, every: int = EVERY, sleep=time.sleep, clock=time.time, broker: str = SIM,
        port: int | None = None) -> None:
    """The node's loop, until a stop file appears or the strategy fails: bring the data up to date (follow), tick, then sleep
    `every` seconds, looking for the stop file every second and writing a heartbeat every BEAT seconds. The trader (and the strategy in it) lives as long as
    the loop. Any other failed tick is logged and tried again at the next wake-up.
    broker="ibkr": the trader is trade.Trader (the account is IBKR's, and each day's orders are sent to it).
    port: the node also answers over HTTP on 127.0.0.1:port for as long as the loop runs (api.py); None: no API."""
    say = functools.partial(log, settings, name, broker=broker)
    d = folder(settings, name, broker=broker)
    other = read_state(settings, name, broker=broker).get("pid")
    if other and other != os.getpid() and _alive(int(other)) and status(settings, name, broker=broker) == RUNNING:
        say(f"not started: process {other} is this strategy's node already")
        return
    (d / "stop").unlink(missing_ok=True)
    _write_state(settings, name, broker, pid=os.getpid(), every=every, started_at=_now(), heartbeat=clock(), stopped_at=None,
                 failed=None, ticking=None)
    say(f"node started (process {os.getpid()}, every {every} s)")
    served = None
    if port:
        from . import api  # lazy: loads fastapi and uvicorn
        served = api.serve(settings, name, broker, port)
        say(f"API at {served.url} (read-only; {served.url}/docs lists what it answers)" if served else
            f"the API could not start on port {port} (another program has it): the node trades on without it")
        _write_state(settings, name, broker, port=port if served else None)
    engine, said, data_at = registry.engine_fingerprint(), False, 0.0
    trader, failed = (trade.Trader(settings) if broker == IBKR else paper.Trader(settings)), None
    try:
        while not (d / "stop").exists():
            _write_state(settings, name, broker, ticking=_now(), heartbeat=clock())
            if clock() >= data_at:                # the data first: the tick then trades the day it brought
                data_at = clock() + DATA_RETRY if follow(settings, say) else 0.0
            try:
                result = tick(settings, name, trader)
            except (paper.PaperError, NodeError) as e:
                failed = str(e)
                result = {"state": "failed", "detail": failed}
            except LiveError as e:                # the broker isn't there (IB Gateway closed, restarting): tried again
                result = {"state": "failed", "detail": f"{e} (tried again at the next wake-up)"}
            except Exception as e:  # noqa: BLE001 -- not the strategy's doing (the data copy, a disk): said, and tried again
                result = {"state": "failed", "detail": f"{type(e).__name__}: {e} (tried again at the next wake-up)"}
                say(traceback.format_exc().rstrip())
            _write_state(settings, name, broker, last_tick=_now(), last_result=result, heartbeat=clock(), ticking=None, failed=failed)
            say(f"{result['state']}: {result['detail']}")
            if failed:
                break
            if not said and registry.engine_fingerprint() != engine:
                said = True
                say(f"QuantLab's engine changed on disk: this node still runs the one it started with. "
                                    f"To use the new one: uv run ql live stop {name}{flag(broker)}, then start it again")
            wake, beat = clock() + every, clock()
            while clock() < wake and not (d / "stop").exists():
                sleep(min(1.0, max(0.0, wake - clock())))       # looks for the stop file every second
                if clock() - beat >= BEAT:
                    beat = clock()
                    _write_state(settings, name, broker, heartbeat=beat)
    finally:
        if served is not None:
            served.stop()
        try:
            trader.close()
        except Exception:  # noqa: BLE001 -- the strategy's on_end_of_algorithm raised: the node still stops, and says so
            say(traceback.format_exc().rstrip())
        (d / "stop").unlink(missing_ok=True)
        _write_state(settings, name, broker, pid=None, stopped_at=_now(), failed=failed, ticking=None)
        say(f"node stopped: the strategy failed; fix it, then uv run ql live start {name}{flag(broker)}" if failed else "node stopped")


def spawn(settings, name: str, every: int = EVERY, broker: str = SIM) -> int:
    """Start the node as a detached background process (it outlives the terminal); returns its pid. Refuses a second node."""
    if status(settings, name, broker=broker) == RUNNING:
        raise NodeError(f"{name} has a node running already (process {read_state(settings, name, broker=broker).get('pid')})")
    d = folder(settings, name, broker=broker)
    d.mkdir(parents=True, exist_ok=True)
    port = free_port(settings, name, broker)
    kw: dict = {"stdin": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True              # its own session: closing the terminal doesn't end it
    _write_state(settings, name, broker, failed=None, last_tick=None, last_result=None)     # before it starts: it writes these itself
    with (d / "node.log").open("a", encoding="utf-8") as out:
        proc = subprocess.Popen([sys.executable, "-m", "quantlab.live.node", "run", name, "--every", str(every),
                                 "--broker", broker, "--port", str(port)], stdout=out, stderr=out, **kw)
    _write_state(settings, name, broker, pid=proc.pid, every=every, started_at=_now(), heartbeat=time.time(), stopped_at=None,
                 port=port)
    return proc.pid


def first_result(settings, name: str, wait: float = FIRST_WAIT, sleep=time.sleep, broker: str = SIM) -> dict | None:
    """What the node spawned just now did in its first tick (`ql live start` shows it): its last_result, once it has one.
    None when it has none after `wait` seconds (a long warm-up or training: it goes on in the background), or it is gone."""
    waited = 0.0
    while waited < wait:
        state = read_state(settings, name, broker=broker)
        if state.get("last_result"):
            return state["last_result"]
        if status(settings, name, broker=broker) != RUNNING:
            return None
        sleep(0.5)
        waited += 0.5
    return None


def stop(settings, name: str, wait: float = 120, sleep=time.sleep, broker: str = SIM) -> bool:
    """Ask the node to stop and wait for it (a tick that is running finishes first). True when it has stopped within `wait`
    seconds; False when it is still finishing a tick (it stops right after). A crashed node is just marked stopped."""
    state = status(settings, name, broker=broker)
    if state in (STOPPED, FAILED, NEVER):
        return True
    if state == CRASHED:
        _write_state(settings, name, broker, pid=None, stopped_at=_now())
        log(settings, name, "marked stopped (the node had gone: killed, or the laptop restarted)", broker)
        return True
    (folder(settings, name, broker=broker) / "stop").touch()
    waited = 0.0
    while waited < wait:
        if not read_state(settings, name, broker=broker).get("pid"):
            return True
        sleep(1)
        waited += 1
    return False


def resume(settings) -> list[tuple[str, str, int]]:
    """Start again every node that went away without being asked (crashed: the laptop restarted, or it was killed), as it
    was started (its interval). A node that was stopped, or whose strategy failed, stays stopped.
    -> [(broker, name, pid)] of the ones started. What `ql autostart on` has the system run (autostart.py)."""
    back = []
    for name, broker in nodes(settings):
        if status(settings, name, broker=broker) != CRASHED:
            continue
        state = read_state(settings, name, broker=broker)
        log(settings, name, "the node had gone (killed, or the laptop restarted): started again by autostart", broker)
        back.append((broker, name, spawn(settings, name, int(state.get("every") or EVERY), broker)))
    return back


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str] | None = None) -> int:
    """python -m quantlab.live.node run <name> [--every 600] [--broker ibkr] [--port 8701]: what ql live start starts.
    python -m quantlab.live.node resume: what `ql autostart on` has the system run; a line per node it started.
    Not for people."""

    p = argparse.ArgumentParser(prog="python -m quantlab.live.node")
    p.add_argument("what", choices=["run", "resume"])
    p.add_argument("name", nargs="?")
    p.add_argument("--every", type=int, default=EVERY)
    p.add_argument("--broker", choices=BROKERS, default=SIM)
    p.add_argument("--port", type=int, default=None)
    args = p.parse_args(argv)
    if args.what == "resume":
        for broker, name, pid in resume(settings_mod.load()):
            print(f"{_now()}  started again: {name} on {broker} (process {pid})", flush=True)
        return 0
    if not args.name:
        p.error("run needs the strategy's name")
    run(settings_mod.load(), args.name, args.every, broker=args.broker, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
