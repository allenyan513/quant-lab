"""Command line: python -m quantlab.jobs, ql job; and the Dockerfile matches the build triggers."""
import argparse
import fnmatch
import json
from datetime import date
from pathlib import Path

from quantlab.cli import build_parser
from quantlab.jobs import cli

ROOT = Path(__file__).resolve().parents[2]


def _parse(argv):
    parser = argparse.ArgumentParser()
    cli.add_commands(parser.add_subparsers(dest="job_command", required=True))
    return parser.parse_args(argv)


def test_daily_arguments():
    a = _parse(["daily", "--as-of", "2026-11-20", "--product", "grades", "--models", "v4, v5", "--test", "--force"])
    assert (a.as_of, a.product, cli._split(a.models), a.test, a.force) == (date(2026, 11, 20), "grades", ["v4", "v5"],
                                                                            True, True)
    a = _parse(["daily"])
    assert (a.as_of, cli._split(a.models), a.test, a.force) == (None, None, False, False)


def test_daily_prints_one_json_line_and_exit_code(deps, world, capsys):
    code = cli.run_daily(_parse(["daily"]), deps.settings, deps=deps)
    assert code == 0
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert json.loads(last)["state"] == "done"
    world.results["v5"] = "failed"
    assert cli.run_daily(_parse(["daily", "--force"]), deps.settings, deps=deps) == 1


def test_daily_bad_day_is_exit_2(deps, capsys):
    assert cli.run_daily(_parse(["daily", "--as-of", "2026-11-26"]), deps.settings, deps=deps) == 2
    assert "not a trading day" in capsys.readouterr().err


def test_watchdog_exit_code(deps):
    assert cli.run_watchdog(_parse(["watchdog"]), deps.settings, deps=deps) == 1        # not published yet


def test_ql_job_is_registered():
    args = build_parser().parse_args(["job", "daily", "--as-of", "2026-11-20"])
    assert args.func is cli.run_daily and args.as_of == date(2026, 11, 20)


def test_trigger_watches_every_dockerfile_source():
    """Every path COPYed in the Dockerfile is in the include of build-triggers.json: only then does the trigger notice changes to the file (moved from the old project)."""
    trigger = json.loads((ROOT / "build-triggers.json").read_text())["quantlab"]
    include = trigger["include"]
    sources = []
    for line in (ROOT / trigger["dockerfile"]).read_text().splitlines():
        parts = line.split()
        if parts and parts[0] == "COPY" and not any(p.startswith("--from") for p in parts):
            sources += [p.rstrip("/") for p in parts[1:-1]]
    assert sources
    for src in sources:
        assert (ROOT / src).exists(), f"the Dockerfile copies {src}, but it is not in the repo"
        probe = src if not (ROOT / src).is_dir() else f"{src}/x.py"
        assert any(fnmatch.fnmatch(probe, pat) for pat in include), f"{src} goes into the image but is not in build-triggers.json"
    assert {"Dockerfile", ".dockerignore"} <= set(include)


def test_dockerignore_lets_in_what_the_dockerfile_copies():
    allowed = [line[1:].rstrip("/") for line in (ROOT / ".dockerignore").read_text().splitlines()
               if line.startswith("!")]
    for line in (ROOT / "Dockerfile").read_text().splitlines():
        parts = line.split()
        if parts and parts[0] == "COPY" and not any(p.startswith("--from") for p in parts):
            for src in parts[1:-1]:
                assert src.rstrip("/") in allowed, f".dockerignore keeps {src} out"


def test_rollback_takes_the_pipeline_lock(fresh_store, connect, capsys):
    from quantlab.core.db import advisory_lock
    from quantlab.core.settings import Settings
    from quantlab.data.store import Store
    from quantlab.jobs.daily import PIPELINE_LOCK

    settings = Settings(data_root=fresh_store.root)
    old = fresh_store.version
    txn = fresh_store.begin("add one more version")
    txn.write("calendar", fresh_store.read("calendar").head(3), replace_table=True)
    new = txn.commit()
    with connect() as conn, advisory_lock(conn, PIPELINE_LOCK):                  # the pipeline is running
        assert cli.run_rollback(_parse(["rollback", old]), settings, connect=connect) == 1
    assert Store(fresh_store.root).version == new
    assert cli.run_rollback(_parse(["rollback", old]), settings, connect=connect) == 0
    assert Store(fresh_store.root).version == old
