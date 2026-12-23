"""A live node runs in a Docker container (Allen 2026-12-21: as QuantConnect's LEAN runs a live algorithm). It is the only way a
node runs: `ql live start` builds the image and starts one container per node, `ql live stop` removes it.

    image       quantlab-node, built from Dockerfile.node: QuantLab's code and its dependencies. Built again at every start
                (Docker reuses what did not change, so it takes a second unless the code or the dependencies changed)
    container   ql-<name>-<broker>, one per node. Docker starts it again when it dies and when Docker itself starts
                (--restart unless-stopped): that is what brings the nodes back after the laptop restarts
    mounts      the data directory at /data read-only, but for the node's own folder in it, where it writes its account;
                strategies/ and .env read-only. Nothing of yours is copied into the image
    data node   ql-data, from the same image: the one container that may write the data (data_node.py; 2026-12-22)
    cloud mode  the container runs in the laptop's mode (QUANTLAB_MODE, QUANTLAB_DATA_ORIGIN). On a laptop working on a
                bucket it gets the laptop's Google credentials file, read-only, to download the data the data node wrote (into
                the data directory, which is that copy: there it is mounted writable);
                a live node writes nothing to the bucket (node.follow)
    port        the node's API (api.py), published on 127.0.0.1 only, the same number inside and outside
    IB Gateway  on the laptop, reached from the container as host.docker.internal (QUANTLAB_IB_HOST)

Every `docker` command QuantLab runs is in this file; tests replace `_docker`. Checked on macOS with Docker Desktop
(2026-12-21): a container reads the data as fast as the laptop does (the same replay: 82.8 s against 81.9 s) and reaches IB
Gateway; on a laptop working on a bucket, a container with the Google credentials file followed the version the data
node had written that day and replayed a strategy on it. An OS file lock is not shared with a container, which is why the data lock is a file (quantlab/data/lock.py).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from quantlab.core import settings as settings_mod
from quantlab.core.errors import QuantLabError
from quantlab.engine import registry

from . import paper

IMAGE = "quantlab-node"
DATA_NODE = "ql-data"                   # the data node's container (data_node.py)
STOP_SECONDS = 60                       # how long the data node gets to drop what it is writing before Docker kills it
FILE = "Dockerfile.node"
GATEWAY = "host.docker.internal"        # the laptop, seen from a container
GOOGLE = "/app/google-credentials.json"  # where a container finds the laptop's Google credentials file (cloud mode)
BUILD_TIMEOUT = 1800                    # the first build downloads the dependencies


class DockerError(QuantLabError):
    """Docker is not there, is not running, or refused a command."""


def container(name: str, broker: str) -> str:
    return f"ql-{name}-{broker}"


def _docker(*args: str, timeout: float | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise DockerError("Docker is not installed: a live node runs in a container",
                          fix="install Docker Desktop (https://docs.docker.com/get-docker/), open it, then run this again") from None
    except subprocess.TimeoutExpired:
        raise DockerError(f"docker {args[0]} did not finish in {timeout:.0f} s", fix="look at Docker Desktop, then run this again") from None


def _must(what: str, *args: str, timeout: float | None = None) -> str:
    done = _docker(*args, timeout=timeout)
    if done.returncode == 0:
        return done.stdout.strip()
    said = (done.stderr or done.stdout).strip()
    if _down(said):
        raise DockerError("Docker is not running: a live node runs in a container",
                          fix="open Docker Desktop, wait until it is running, then run this again")
    raise DockerError(f"{what} failed: {' | '.join(said.splitlines()[-3:])}")


def _down(said: str) -> bool:
    low = said.lower()
    return "docker daemon" in low or "docker api" in low or "docker.sock" in low


def build() -> None:
    """Build (or find unchanged) the node image from this checkout."""
    repo = settings_mod.REPO
    _must("building the node image", "build", "-q", "-f", str(repo / FILE), "-t", IMAGE, str(repo), timeout=BUILD_TIMEOUT)


def has_image() -> bool:
    return _docker("image", "inspect", IMAGE).returncode == 0


def run(settings, name: str, every: int, broker: str, port: int) -> str:
    """Start the node's container, in place of any it left; returns the container's name. The node's own output (a Python
    error before its first line) goes to node.log, where `ql live logs` reads."""
    c = container(name, broker)
    remove(name, broker)
    log = f"/data/{paper.home(name, broker)}/node.log"
    data, own = Path(settings.data_root).resolve(), paper.home(name, broker)
    (data / own).mkdir(parents=True, exist_ok=True)         # Docker can't make it inside a read-only mount
    mounts = ["-v", f"{data}:/data"] if settings.cloud else ["-v", f"{data}:/data:ro", "-v", f"{data / own}:/data/{own}"]
    args = ["run", "-d", "--name", c, "--restart", "unless-stopped", "--label", "quantlab.node=1",
            "-p", f"127.0.0.1:{port}:{port}",
            *mounts,
            "-v", f"{Path(registry.STRATEGIES).resolve()}:/app/strategies:ro",
            *_env_file(settings),
            "--add-host", f"{GATEWAY}:host-gateway",
            "-e", f"QUANTLAB_IB_HOST={GATEWAY}", "-e", f"QUANTLAB_CODE_VERSION={settings.code_version}",
            *_mode(settings),
            *_as_me(),
            "--entrypoint", "sh", IMAGE,
            "-c", f'exec python -m quantlab.live.node run "$@" >> {log} 2>&1', "node",
            name, "--every", str(every), "--broker", broker, "--port", str(port), "--host", "0.0.0.0", "--hold"]
    _must(f"starting the container {c}", *args, timeout=120)
    return c


def run_data_node(settings, years: float | None, port: int | None = None) -> str:
    """Start the data node's container (none may be there): the only one that gets the data directory writable. port: its
    page (data_api.py), published on 127.0.0.1 only, as a live node's API is."""
    _must(f"starting the container {DATA_NODE}",
          "run", "-d", "--name", DATA_NODE, "--restart", "unless-stopped", "--label", "quantlab.node=1",
          *(["-p", f"127.0.0.1:{port}:{port}"] if port else []),
          "-v", f"{Path(settings.data_root).resolve()}:/data", *_env_file(settings),
          "-e", f"QUANTLAB_CODE_VERSION={settings.code_version}", *_as_me(),
          "--entrypoint", "sh", IMAGE,
          "-c", 'exec python -m quantlab.live.data_node run "$@" >> /data/node/node.log 2>&1', "node",
          *(["--years", f"{years:g}"] if years else []), *(["--port", str(port), "--host", "0.0.0.0"] if port else []), timeout=120)
    return DATA_NODE


def stop_data_node() -> bool:
    """End the data node (it is told first, so it lets go of the data lock) and remove its container. False: there was none."""
    if _state(DATA_NODE) is None:
        return False
    _must(f"stopping the container {DATA_NODE}", "stop", "-t", str(STOP_SECONDS), DATA_NODE, timeout=STOP_SECONDS + 60)
    _must(f"removing the container {DATA_NODE}", "rm", "-f", DATA_NODE, timeout=120)
    return True


def _env_file(settings) -> list[str]:
    """.env, when this run read it, mounted read-only."""
    env = settings_mod.BASE_FILE if settings.env_file is not None else None
    return ["-v", f"{env.resolve()}:/app/.env:ro"] if env is not None and env.is_file() else []


def _mode(settings) -> list[str]:
    """The container runs in the laptop's mode, whatever file said so. In cloud mode its data directory is the same copy of
    the same master; a master in a bucket is read with the laptop's Google credentials file, given read-only."""
    if not settings.cloud:
        return []
    args = ["-e", "QUANTLAB_MODE=cloud", "-e", f"QUANTLAB_DATA_ORIGIN={settings.data_origin}"]
    if settings.google_credentials is not None:
        args += ["-v", f"{settings.google_credentials.resolve()}:{GOOGLE}:ro", "-e", f"GOOGLE_APPLICATION_CREDENTIALS={GOOGLE}"]
    return args


def _as_me() -> list[str]:
    """On Linux a container writes as root unless told who it is; Docker Desktop (macOS, Windows) maps the files to you."""
    if sys.platform.startswith("linux"):
        return ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]
    return []


def state(name: str, broker: str) -> str | None:
    """Docker's word for the node's container ("running", "restarting", "exited", ...); None when there is none."""
    return _state(container(name, broker))


def _state(container: str) -> str | None:
    done = _docker("inspect", "-f", "{{.State.Status}}", container)
    if done.returncode == 0:
        return done.stdout.strip() or None
    if _down((done.stderr or done.stdout).strip()):
        raise DockerError("Docker is not running: a live node runs in a container",
                          fix="open Docker Desktop, wait until it is running, then run this again")
    return None


def remove(name: str, broker: str) -> bool:
    """Remove the node's container, running or not. False when there was none."""
    if state(name, broker) is None:
        return False
    _must(f"removing the container {container(name, broker)}", "rm", "-f", container(name, broker), timeout=120)
    return True
