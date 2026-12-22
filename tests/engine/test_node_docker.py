"""A node runs in a Docker container (quantlab/live/docker.py, node.spawn and node.stop; 2026-12-21). No test runs Docker:
conftest's `no_docker` records the commands. What a real container does was checked by hand (the PR says how); the command
it runs is tested as a process in test_paper_nodes.py."""
import re
import subprocess
import time
from datetime import UTC, datetime

import pytest

from quantlab.cli import main
from quantlab.core import settings as settings_mod
from quantlab.core.settings import Settings
from quantlab.engine import registry
from quantlab.live import docker, ibkr, node, trade


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTLAB_DATA", str(tmp_path / "data"))
    return Settings(data_root=tmp_path / "data", code_version="abc1234")


def said(calls, verb: str) -> list[tuple]:
    return [c for c in calls if c[0] == verb]


def test_start_builds_the_image_and_runs_one_container_per_node(settings, no_docker):
    assert node.spawn(settings, "daily", 300) == "ql-daily-sim"
    assert [c[0] for c in no_docker] == ["build", "inspect", "inspect", "run"]            # nothing to remove first
    [build] = said(no_docker, "build")
    assert build[-1] == str(settings_mod.REPO) and build[build.index("-f") + 1].endswith("Dockerfile.node")
    [run] = said(no_docker, "run")
    port = node.read_state(settings, "daily")["port"]
    assert run[run.index("--name") + 1] == "ql-daily-sim" and run[run.index("--restart") + 1] == "unless-stopped"
    assert run[run.index("-p") + 1] == f"127.0.0.1:{port}:{port}"                         # the API: this laptop only
    mounts = [run[i + 1] for i, a in enumerate(run) if a == "-v"]
    data = settings.data_root.resolve()
    assert f"{data}:/data:ro" in mounts and f"{data}/live/daily/sim:/data/live/daily/sim" in mounts     # it can write its account, never the data
    assert f"{data}:/data" not in mounts and (data / "live/daily/sim").is_dir()
    assert f"{registry.STRATEGIES.resolve()}:/app/strategies:ro" in mounts                # your code: read, never changed
    assert "QUANTLAB_IB_HOST=host.docker.internal" in run and "QUANTLAB_CODE_VERSION=abc1234" in run
    assert run[run.index(docker.IMAGE) + 1:run.index(docker.IMAGE) + 3] == (
        "-c", 'exec python -m quantlab.live.node run "$@" >> /data/live/daily/sim/node.log 2>&1')
    assert run[-10:] == ("daily", "--every", "300", "--broker", "sim", "--port", str(port), "--host", "0.0.0.0", "--hold")
    state = node.read_state(settings, "daily")
    assert state["container"] == "ql-daily-sim" and node.status(settings, "daily") == node.RUNNING
    with pytest.raises(node.NodeError, match="has a node running on sim already"):
        node.spawn(settings, "daily", 300)

    node.spawn(settings, "daily", 300, "ibkr")                                             # the same strategy's other node
    assert said(no_docker, "run")[-1][3] == "ql-daily-ibkr"
    assert node.read_state(settings, "daily", "ibkr")["port"] != port


def test_the_logs_time_is_utc_like_every_other_time_of_a_node(settings, no_docker):
    """Allen 2026-12-22: node.log had the laptop's local time while node.json and the API had UTC, hours apart."""
    node.log(settings, "daily", "hello")
    [line] = (node.folder(settings, "daily") / "node.log").read_text().splitlines()
    stamp, _, message = line.partition("  ")
    assert message == "hello" and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp)
    assert abs((datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) - datetime.now(UTC)).total_seconds()) < 60
    node.spawn(settings, "daily", 300)
    assert not [a for a in said(no_docker, "run")[0] if a.startswith("TZ=")]         # the container is on UTC and stays so


def test_a_container_keeps_its_own_pid(settings):
    """Process 1 of a container is not process 1 of the laptop: only the heartbeat says whether the node is there."""
    node._write_state(settings, "daily", pid=node.INSIDE, container="ql-daily-sim", every=60, heartbeat=time.time())
    assert node.status(settings, "daily") == node.RUNNING
    assert node.status(settings, "daily", now=time.time() + 60 * node.STALE_BEATS + 5) == node.CRASHED


def test_stop_asks_the_node_then_removes_its_container(settings, no_docker, monkeypatch):
    node.spawn(settings, "daily", 300)
    there = [True]

    def fake(*args, timeout=None):
        no_docker.append(args)
        if args[0] == "inspect":
            return subprocess.CompletedProcess(args, 0 if there[0] else 1, "running\n" if there[0] else "", "")
        if args[0] == "rm":
            there[0] = False
        return subprocess.CompletedProcess(args, 0, "", "")
    monkeypatch.setattr(docker, "_docker", fake)
    del no_docker[:]
    stop = node.folder(settings, "daily") / "stop"

    def the_node_stops(seconds):                       # what the node does when it sees the file
        assert stop.exists() and not said(no_docker, "rm")                    # asked first: nothing is removed under a tick
        node._write_state(settings, "daily", pid=None)
    assert node.stop(settings, "daily", sleep=lambda s: None, wait=3) is False      # still in a tick: the container stays
    assert stop.exists() and not said(no_docker, "rm")
    assert node.stop(settings, "daily", sleep=the_node_stops) is True
    assert said(no_docker, "rm") == [("rm", "-f", "ql-daily-sim")] and not stop.exists()
    assert node.status(settings, "daily") == node.STOPPED

    there[0] = True                                    # a failed node's container is still there, doing nothing
    node._write_state(settings, "daily", pid=None, failed="ZeroDivisionError")
    del no_docker[:]
    assert node.stop(settings, "daily") is True and said(no_docker, "rm") == [("rm", "-f", "ql-daily-sim")]


def test_docker_not_running_says_what_to_do(settings, monkeypatch, capsys):
    monkeypatch.setattr(docker, "_docker", lambda *a, timeout=None: subprocess.CompletedProcess(
        a, 1, "", "failed to connect to the docker API at unix:///x/docker.sock; check if the daemon is running"))
    with pytest.raises(docker.DockerError, match="Docker is not running") as e:
        node.spawn(settings, "daily", 300)
    assert "open Docker Desktop" in e.value.fix
    assert node.status(settings, "daily") == node.NEVER                       # nothing was recorded as started
    monkeypatch.setattr("quantlab.core.settings.load", lambda: settings)
    assert main(["live", "start", "momentum_top20"]) == 1
    assert "Docker is not running" in capsys.readouterr().err


def test_docker_not_installed_says_what_to_do(monkeypatch):
    monkeypatch.undo()                                 # the real _docker, with no docker command to find

    def missing(*a, **k):
        raise FileNotFoundError("docker")
    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(docker.DockerError, match="Docker is not installed") as e:
        docker.build()
    assert "install Docker Desktop" in e.value.fix


def test_on_a_laptop_working_on_a_bucket_the_container_gets_the_mode_and_the_credentials_read_only(tmp_path, no_docker):
    """Cloud mode: the data node (the service) writes the master copy; a live node's container downloads from it, with the
    laptop's Google credentials file mounted read-only."""
    key = tmp_path / "adc.json"
    key.write_text("{}")
    cloud = Settings(data_root=tmp_path / "data", mode="cloud", data_origin="gs://some-bucket", code_version="t",
                     google_credentials=key)
    node.spawn(cloud, "daily", 300)
    [run] = said(no_docker, "run")
    assert "QUANTLAB_MODE=cloud" in run and "QUANTLAB_DATA_ORIGIN=gs://some-bucket" in run
    assert f"{(tmp_path / 'data').resolve()}:/data" in run                     # its data directory is the copy it downloads into
    assert f"{key.resolve()}:{docker.GOOGLE}:ro" in run and f"GOOGLE_APPLICATION_CREDENTIALS={docker.GOOGLE}" in run


def test_a_local_laptop_gives_the_container_no_mode_and_no_google_file(settings, no_docker):
    node.spawn(settings, "daily", 300)
    [run] = said(no_docker, "run")
    assert not [a for a in run if "QUANTLAB_MODE" in a or "GOOGLE" in a or "google" in a]


def test_a_bucket_and_no_google_credentials_file_starts_no_container(tmp_path, no_docker):
    cloud = Settings(data_root=tmp_path / "data", mode="cloud", data_origin="gs://some-bucket", code_version="t")
    with pytest.raises(node.NodeError, match="no Google credentials file") as e:
        node.spawn(cloud, "daily", 300)
    assert "gcloud auth application-default login" in e.value.fix and no_docker == []


def test_the_google_credentials_file_is_the_one_named_and_only_if_it_exists(tmp_path):
    key = tmp_path / "key.json"
    assert settings_mod.load({"GOOGLE_APPLICATION_CREDENTIALS": str(key)}).google_credentials is None
    key.write_text("{}")
    assert settings_mod.load({"GOOGLE_APPLICATION_CREDENTIALS": str(key)}).google_credentials == key
    assert settings_mod.load({}).google_credentials is None                 # a test never looks in the home directory


def test_the_gateway_is_the_laptop_also_from_a_container(monkeypatch):
    assert settings_mod.load({}).ib_host == "127.0.0.1"
    inside = settings_mod.load({"QUANTLAB_IB_HOST": "host.docker.internal", "QUANTLAB_IB_ACCOUNT": "DU1234567"})
    seen = {}
    monkeypatch.setattr(ibkr.Ibkr, "connect", classmethod(lambda cls, account, send=False, host=ibkr.HOST: seen.update(host=host)))
    trade.connect(inside)
    assert seen == {"host": "host.docker.internal"}
