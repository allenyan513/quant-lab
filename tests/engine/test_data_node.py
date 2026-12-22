"""The data node (quantlab/live/data_node.py): the one container that writes the data. No test runs Docker or a data source:
what it does with the data is quantlab/jobs/setup.py's, tested in tests/data/test_setup.py."""
import dataclasses
import json
import subprocess
import time
from datetime import date, datetime

import pytest

from quantlab.cli import main
from quantlab.core import NY
from quantlab.core.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.core.settings import Settings
from quantlab.jobs import setup
from quantlab.live import data_api, data_node, docker


@pytest.fixture
def settings(tmp_path, monkeypatch):
    s = Settings(data_root=tmp_path / "data", code_version="abc1234")
    monkeypatch.setattr("quantlab.core.settings.load", lambda *a: s)
    return s


def said(calls, verb: str) -> list[tuple]:
    return [c for c in calls if c[0] == verb]


@pytest.mark.parametrize(("now", "day"), [
    ((2024, 1, 3, 18, 29), date(2024, 1, 2)),          # the close is there, but the cloud pipeline may be using the key
    ((2024, 1, 3, 18, 30), date(2024, 1, 3)),
    ((2024, 1, 4, 9, 0), date(2024, 1, 3)),
    ((2024, 1, 6, 12, 0), date(2024, 1, 5)),           # a Saturday: Friday's
])
def test_a_day_is_due_from_half_past_six_in_new_york(now, day):
    assert data_node.due(datetime(*now, tzinfo=NY)) == day


def test_a_first_load_runs_only_when_a_person_asked_for_it_and_then_updates_follow(settings, monkeypatch):
    done, state = [], ["first"]
    monkeypatch.setattr(setup, "state", lambda s: state[0])

    def first_load(s, years, french_get, log):
        done.append(("load", years))
        state[0] = "catch_up"
    monkeypatch.setattr(setup, "first_load", first_load)
    monkeypatch.setattr(setup, "behind", lambda s, day: False)
    assert "no data yet" in data_node.step(settings, None, lambda m: None) and done == []
    assert data_node.step(settings, 20, lambda m: None) == "" and done == [("load", 20)]

    monkeypatch.setattr(setup, "behind", lambda s, day: True)
    monkeypatch.setattr(data_node, "updated_through", lambda store: date(2024, 1, 2))
    monkeypatch.setattr(data_node, "Store", lambda root: None)
    monkeypatch.setattr(data_node, "due", lambda: date(2024, 1, 3))
    monkeypatch.setattr(setup, "catch_up", lambda s, day, log: done.append(("update", day)))
    assert data_node.step(settings, 20, lambda m: None) == "" and done[1:] == [("update", date(2024, 1, 3))]
    state[0] = "resume"                                # stopped midway: it goes on without being asked
    data_node.step(settings, None, lambda m: None)
    assert done[2] == ("load", setup.DEFAULT_YEARS)


@pytest.mark.parametrize(("error", "words"), [
    (DataNotReady("SPY missing"), "doesn't have the close yet (SPY missing)"),
    (DataCheckFailed([]), "a data check failed, nothing was written"),
    (QuantLabError("Another QuantLab job is writing data/", fix="wait for it"), "Another QuantLab job is writing data/ (wait for it)"),
    (OSError("no route to host"), "OSError: no route to host"),
])
def test_a_failure_is_said_and_tried_again(settings, monkeypatch, error, words):
    def fails(s, day, log):
        raise error
    monkeypatch.setattr(setup, "state", lambda s: "catch_up")
    monkeypatch.setattr(setup, "behind", lambda s, day: True)
    monkeypatch.setattr(data_node, "updated_through", lambda store: date(2024, 1, 2))
    monkeypatch.setattr(data_node, "Store", lambda root: None)
    monkeypatch.setattr(setup, "catch_up", fails)
    lines, waits, whys = [], [], []
    assert words in data_node.step(settings, None, lines.append) and lines[-1].endswith("tried again in 30 minutes")

    monkeypatch.setattr(data_node, "step", lambda *a: whys.append(1) or ("" if len(whys) > 1 else "late"))

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            raise SystemExit(0)                        # docker stop
    with pytest.raises(SystemExit):
        data_node.run(settings, sleep=sleep)
    assert waits == [data_node.RETRY, data_node.EVERY]
    assert data_node.status(settings) == data_node.STOPPED


def test_the_state_is_told_from_the_heartbeat(settings):
    assert data_node.status(settings) == data_node.NEVER
    data_node._State(settings, pid=1).write()
    assert data_node.status(settings) == data_node.RUNNING
    assert data_node.status(settings, now=time.time() + data_node.STALE + 5) == data_node.CRASHED


def test_the_data_node_is_the_only_container_that_can_write_the_data(settings, no_docker):
    assert data_node.start(settings, 20) == "ql-data"
    [run] = said(no_docker, "run")
    assert f"{settings.data_root.resolve()}:/data" in run and run[run.index("--restart") + 1] == "unless-stopped"
    port = data_node.read_state(settings)["port"]
    assert run[-7:] == ("node", "--years", "20", "--port", str(port), "--host", "0.0.0.0") and "quantlab.live.data_node run" in run[-8]
    assert run[run.index("-p") + 1] == f"127.0.0.1:{port}:{port}"      # its page: this machine only
    assert data_node.PORT - data_node.PORTS < port <= data_node.PORT
    assert data_node.status(settings) == data_node.RUNNING


def test_whoever_starts_it_is_the_judge_on_its_page_and_the_running_node_keeps_that(settings, no_docker, monkeypatch):
    monkeypatch.setattr(data_node.registry, "git_author", lambda: "Ada")
    data_node.start(settings)
    assert data_node.read_state(settings)["by"] == "Ada"
    served = []
    monkeypatch.setattr(data_api, "serve", lambda s, port, host: served.append((port, host)) or None)
    monkeypatch.setattr(data_node, "step", lambda *a: (_ for _ in ()).throw(SystemExit(0)))
    with pytest.raises(SystemExit):
        data_node.run(settings, port=8700, host="0.0.0.0")
    assert served == [(8700, "0.0.0.0")] and data_node.read_state(settings)["by"] == "Ada"
    assert "port 8700 is taken: no page" in (data_node.folder(settings) / "node.log").read_text()    # serve said no: it goes on

    monkeypatch.setattr(data_node.registry, "git_author", lambda: (_ for _ in ()).throw(QuantLabError("no name")))
    data_node.start(settings)
    assert data_node.read_state(settings)["by"] is None            # the page then takes no verdict (test_data_page.py)


def test_a_container_that_does_not_start_is_not_recorded_as_running(settings, monkeypatch):
    monkeypatch.setattr(docker, "run_data_node", lambda s, years, port: (_ for _ in ()).throw(docker.DockerError("no")))
    with pytest.raises(docker.DockerError):
        data_node.start(settings)
    assert data_node.status(settings) == data_node.STOPPED


def test_stop_lets_it_finish_then_removes_it(settings, no_docker, monkeypatch):
    data_node._State(settings, pid=1).write()
    assert data_node.stop(settings) is False and data_node.status(settings) == data_node.STOPPED      # no container was left
    monkeypatch.setattr(docker, "_docker", lambda *a, timeout=None: no_docker.append(a) or subprocess.CompletedProcess(a, 0, "running\n", ""))
    del no_docker[:]
    assert data_node.stop(settings) is True
    assert [c[0] for c in no_docker] == ["inspect", "stop", "rm"]


def test_ql_live_start_brings_it_up_only_when_the_data_is_this_machines_and_loaded(settings, no_docker, monkeypatch):
    for state, started in (("first", False), ("fake", False), ("catch_up", True)):
        monkeypatch.setattr(setup, "state", lambda s, state=state: state)
        assert data_node.ensure(settings) is started
    assert data_node.ensure(settings) is False and len(said(no_docker, "run")) == 1                   # it runs already
    cloud = dataclasses.replace(settings, mode="cloud", data_origin="gs://some-bucket", data_root=settings.data_root / "copy")
    assert data_node.ensure(cloud) is False
    with pytest.raises(QuantLabError, match="QUANTLAB_MODE is cloud"):
        data_node.start(cloud)


def test_the_commands(settings, no_docker, monkeypatch, capsys):
    assert main(["data", "node", "status"]) == 1 and "never started" in capsys.readouterr().out
    assert main(["data", "node", "logs"]) == 1
    monkeypatch.setattr(setup, "state", lambda s: "catch_up")
    assert main(["data", "node", "start", "--years", "20"]) == 2 and not said(no_docker, "run")
    assert main(["data", "node", "start"]) == 0 and len(said(no_docker, "run")) == 1
    data_node.log(settings, "hello")
    assert main(["data", "node", "logs"]) == 0 and "Z  hello" in capsys.readouterr().out
    assert main(["data", "node", "start"]) == 0 and len(said(no_docker, "run")) == 1                  # one is enough
    assert main(["data", "node", "stop"]) == 0
    assert json.loads((settings.data_root / "node" / "node.json").read_text())["pid"] is None
