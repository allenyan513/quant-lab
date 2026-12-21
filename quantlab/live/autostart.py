"""Autostart: the nodes come back by themselves after the laptop restarts, or after one was killed (2026-12-21).

    ql autostart on | off          one switch for this laptop, for paper and live nodes alike (quantlab/cli/autostart.py)

What comes back is decided in node.resume(): every node that went away without being asked (`crashed`: it has a process
recorded and no heartbeat), started again as it was started (its interval, and `--send` for a live node that had it). A node
stopped with `ql paper stop` / `ql live stop`, or stopped because its strategy failed, stays stopped.

What runs it is the operating system. On macOS a launchd agent of the logged-in user,
~/Library/LaunchAgents/com.quantlab.nodes.plist, runs

    <this environment's python> -m quantlab.live.node resume

at login and every EVERY seconds after (so a node that was killed comes back too), in the repository's folder, with the data
directory and the settings file `ql autostart on` saw; what it starts is written to <data>/autostart.log. Other systems: the
command line above is all there is to schedule (command_line()); `ql autostart on` prints it.

It needs a logged-in user (an agent, not a daemon: a node reads that user's files and reaches IB Gateway on that user's
desktop), and a laptop that is awake: a sleeping laptop runs nothing, a node in it catches up when it wakes.
"""
from __future__ import annotations

import os
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path

from quantlab.core import settings as settings_mod
from quantlab.core.errors import QuantLabError

LABEL = "com.quantlab.nodes"
EVERY = 600                 # seconds between two looks for a node that went away
ON, OFF, UNLOADED = "on", "off", "not loaded"


class AutostartError(QuantLabError):
    """Autostart can't be switched here (another operating system, or launchd refused)."""


def supported() -> bool:
    return sys.platform == "darwin"


def command() -> list[str]:
    return [sys.executable, "-m", "quantlab.live.node", "resume"]


def command_line() -> str:
    """The same as one shell line, for a scheduler of your own (cron, systemd, Task Scheduler)."""
    return f"cd {shlex.quote(str(settings_mod.REPO))} && {shlex.join(command())}"


def path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_path(settings) -> Path:
    return Path(settings.data_root) / "autostart.log"


def plist(settings) -> bytes:
    """The launchd agent. The data directory and a settings file outside the repository are passed on by name, since launchd
    starts it with none of the terminal's environment (`.env` in the repository is read as always)."""
    env = {"QUANTLAB_DATA": str(Path(settings.data_root).resolve())}
    if settings.env_file and Path(settings.env_file).resolve() != settings_mod.BASE_FILE.resolve():
        env["QUANTLAB_ENV_FILE"] = str(Path(settings.env_file).resolve())
    out = str(log_path(settings).resolve())
    return plistlib.dumps({"Label": LABEL, "ProgramArguments": command(), "WorkingDirectory": str(settings_mod.REPO),
                           "EnvironmentVariables": env, "RunAtLoad": True, "StartInterval": EVERY,
                           "StandardOutPath": out, "StandardErrorPath": out, "ProcessType": "Background"})


def status() -> str:
    """ON: the agent's file is there and launchd has it. UNLOADED: the file is there and launchd doesn't have it (switch it on
    again). OFF: no file."""
    if not supported() or not path().is_file():
        return OFF
    return ON if _launchctl("print", f"{_domain()}/{LABEL}").returncode == 0 else UNLOADED


def on(settings) -> Path:
    """Write the agent and hand it to launchd, which runs it at once (a node that is gone comes back now) and at every login.
    Run again after moving the repository or the data: it writes the paths of this run. -> the agent's file."""
    if not supported():
        raise AutostartError("ql autostart sets up macOS only, so far",
                             fix=f"have your system run this at login and every {EVERY // 60} minutes: {command_line()}")
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    Path(settings.data_root).mkdir(parents=True, exist_ok=True)
    _launchctl("bootout", f"{_domain()}/{LABEL}")                # an older one, if any: launchd refuses a second
    target.write_bytes(plist(settings))
    done = _launchctl("bootstrap", _domain(), str(target))
    if done.returncode != 0:
        raise AutostartError(f"launchd did not take {target}: {(done.stderr or done.stdout or '').strip() or done.returncode}",
                             fix="uv run ql autostart off, then on again")
    return target


def off() -> bool:
    """Take the agent away from launchd and delete its file. -> whether there was one. Running nodes go on running."""
    if not supported():
        return False
    there = path().is_file()
    _launchctl("bootout", f"{_domain()}/{LABEL}")
    path().unlink(missing_ok=True)
    return there


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)
