"""ql autostart (quantlab/live/autostart.py, node.resume, quantlab/cli/autostart.py): a node that went away without being
asked is started again as it was started, and nothing else is; the launchd agent runs that at login and every ten minutes,
with this laptop's data directory and settings file; on, off, and a system it can't set up. launchd itself is never called here:
every test gets a recorder in its place and a folder of its own for the agent's file."""
import dataclasses
import os
import plistlib
import subprocess
import sys
import time

import pytest

from quantlab.cli import main
from quantlab.core import settings as settings_mod
from quantlab.core.settings import Settings
from quantlab.live import autostart, node, trade


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTLAB_DATA", str(tmp_path / "data"))
    return Settings(data_root=tmp_path / "data", code_version="test")


@pytest.fixture(autouse=True)
def launchd(tmp_path, monkeypatch):
    """launchctl's calls, recorded; `refuses`: the verbs it answers with an error; `loaded`: what `print` finds."""
    class Calls(list):
        refuses, loaded = frozenset(), False
    calls = Calls()
    calls.refuses = set()

    def launchctl(*args):
        calls.append(args)
        if args[0] == "bootstrap" and "bootstrap" not in calls.refuses:
            calls.loaded = True
        if args[0] == "bootout":
            calls.loaded = False
        bad = args[0] in calls.refuses or (args[0] == "print" and not calls.loaded)
        return subprocess.CompletedProcess(args, 5 if bad else 0, "", "Bootstrap failed: 5: Input/output error" if bad else "")
    monkeypatch.setattr(autostart, "_launchctl", launchctl)
    monkeypatch.setattr(autostart, "path", lambda: tmp_path / "LaunchAgents" / f"{autostart.LABEL}.plist")
    monkeypatch.setattr(autostart, "supported", lambda: True)
    return calls


def dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


@pytest.fixture
def spawned(settings, monkeypatch):
    """Five nodes in every state a node can be left in; node.spawn records what it was asked for instead of starting it."""
    now = time.time()
    node._write_state(settings, "gone", pid=dead_pid(), every=300, heartbeat=now)                        # the laptop restarted
    node._write_state(settings, "sender", trade.KIND, pid=dead_pid(), every=600, heartbeat=now, send=True)
    node._write_state(settings, "stopped", pid=None, every=600, heartbeat=now, stopped_at="2026-12-21T01:00:00Z")
    node._write_state(settings, "failed", pid=None, every=600, heartbeat=now, failed="the strategy raised")
    node._write_state(settings, "running", pid=os.getpid(), every=600, heartbeat=now)
    got = []
    monkeypatch.setattr(node, "spawn", lambda s, name, every, kind="paper", send=False: got.append((name, every, kind, send)) or 4242)
    return got


def test_resume_starts_again_what_went_away_as_it_was_started(settings, spawned):
    assert node.resume(settings) == [("paper", "gone", 4242), ("live", "sender", 4242)]
    assert spawned == [("gone", 300, "paper", False), ("sender", 600, "live", True)]       # stopped, failed, running: left alone
    assert "started again by autostart" in (node.folder(settings, "gone") / "node.log").read_text(encoding="utf-8")
    assert not (node.folder(settings, "stopped") / "node.log").exists()


def test_what_the_system_runs_says_what_it_started(settings, spawned, monkeypatch, capsys):
    monkeypatch.setattr(settings_mod, "load", lambda: settings)
    assert node.main(["resume"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2 and out[0].endswith("started again: paper gone (process 4242)")
    assert out[1].endswith("started again: live sender (process 4242)")


def test_the_agent_runs_resume_at_login_and_every_ten_minutes(settings, tmp_path):
    agent = plistlib.loads(autostart.plist(settings))
    assert agent["ProgramArguments"] == [sys.executable, "-m", "quantlab.live.node", "resume"]
    assert agent["RunAtLoad"] is True and agent["StartInterval"] == 600 and agent["Label"] == "com.quantlab.nodes"
    assert agent["WorkingDirectory"] == str(settings_mod.REPO)
    assert agent["EnvironmentVariables"] == {"QUANTLAB_DATA": str((tmp_path / "data").resolve())}
    assert agent["StandardOutPath"] == str((tmp_path / "data" / "autostart.log").resolve())
    mine = dataclasses.replace(settings, env_file=tmp_path / "prod.env")                   # a settings file outside the repository
    assert plistlib.loads(autostart.plist(mine))["EnvironmentVariables"]["QUANTLAB_ENV_FILE"] == str((tmp_path / "prod.env").resolve())
    repo = dataclasses.replace(settings, env_file=settings_mod.BASE_FILE)                  # .env: read anyway
    assert "QUANTLAB_ENV_FILE" not in plistlib.loads(autostart.plist(repo))["EnvironmentVariables"]


def test_on_then_off(settings, launchd):
    assert autostart.status() == autostart.OFF
    target = autostart.on(settings)
    domain = f"gui/{os.getuid()}"
    assert [c[0] for c in launchd] == ["bootout", "bootstrap"] and launchd[-1] == ("bootstrap", domain, str(target))
    assert plistlib.loads(target.read_bytes())["Label"] == autostart.LABEL and autostart.status() == autostart.ON
    autostart.on(settings)                                                                 # again (the repository moved): replaced
    assert [c[0] for c in launchd][-2:] == ["bootout", "bootstrap"]
    assert autostart.off() is True and not target.exists() and launchd[-1] == ("bootout", f"{domain}/{autostart.LABEL}")
    assert autostart.status() == autostart.OFF and autostart.off() is False


def test_launchd_refusing_is_said(settings, launchd):
    launchd.refuses.add("bootstrap")
    with pytest.raises(autostart.AutostartError, match="launchd did not take"):
        autostart.on(settings)
    assert autostart.status() == autostart.UNLOADED                                        # the file is there, launchd has none


def test_ql_autostart(settings, spawned, launchd, capsys):
    assert main(["autostart"]) == 0
    out = capsys.readouterr().out
    assert "Autostart is off" in out and "uv run ql autostart on" in out
    assert main(["autostart", "on"]) == 0
    out = capsys.readouterr().out
    rows = {line.split()[0]: line.split()[1:] for line in out.splitlines() if line.split()[:1] and line.split()[0] in
            ("gone", "sender", "running", "stopped", "failed")}
    assert "Autostart on" in out and rows == {"gone": ["paper", "crashed", "-"], "sender": ["live", "crashed", "yes"],
                                              "running": ["paper", "running", "-"]}
    assert main(["autostart"]) == 0 and "Autostart is on" in capsys.readouterr().out
    assert main(["autostart", "off"]) == 0 and "Autostart off" in capsys.readouterr().out
    assert main(["autostart", "off"]) == 0 and "Autostart was not on" in capsys.readouterr().out
    launchd.refuses.add("bootstrap")
    assert main(["autostart", "on"]) == 1 and "launchd did not take" in capsys.readouterr().err
    assert main(["autostart"]) == 1 and "set up but not loaded" in capsys.readouterr().out


def test_another_system_is_given_the_line_to_schedule(settings, launchd, monkeypatch, capsys):
    monkeypatch.setattr(autostart, "supported", lambda: False)
    assert main(["autostart", "on"]) == 1
    err = capsys.readouterr().err
    assert "macOS only" in err and "-m quantlab.live.node resume" in err and f"cd {settings_mod.REPO}" in err
    assert launchd == [] and autostart.status() == autostart.OFF and autostart.off() is False
