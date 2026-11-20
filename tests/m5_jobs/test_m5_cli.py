"""命令行（契约 K13）：python -m quantlab.jobs、ql job；以及 Dockerfile 和构建触发器对得上。"""
import argparse
import fnmatch
import json
from datetime import date
from pathlib import Path

from quantlab.cli import build_parser
from quantlab.jobs import __main__ as jobs_main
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
    assert "不是交易日" in capsys.readouterr().err


def test_watchdog_exit_code(deps):
    assert cli.run_watchdog(_parse(["watchdog"]), deps.settings, deps=deps) == 1        # 还没发布


def test_phase_b_jobs_say_so(capsys):
    assert jobs_main.main(["maintenance", "gc"]) == 2
    assert "B 阶段" in capsys.readouterr().err


def test_ql_job_is_registered():
    args = build_parser().parse_args(["job", "daily", "--as-of", "2026-11-20"])
    assert args.func is cli.run_daily and args.as_of == date(2026, 11, 20)


def test_trigger_watches_every_dockerfile_source():
    """Dockerfile 里 COPY 的每个路径都在 build-triggers.json 的 include 里：改了文件触发器才会认（从旧项目搬来）。"""
    trigger = json.loads((ROOT / "build-triggers.json").read_text())["quantlab"]
    include = trigger["include"]
    sources = []
    for line in (ROOT / trigger["dockerfile"]).read_text().splitlines():
        parts = line.split()
        if parts and parts[0] == "COPY" and not any(p.startswith("--from") for p in parts):
            sources += [p.rstrip("/") for p in parts[1:-1]]
    assert sources
    for src in sources:
        assert (ROOT / src).exists(), f"Dockerfile 要复制 {src}，但仓库里没有"
        probe = src if not (ROOT / src).is_dir() else f"{src}/x.py"
        assert any(fnmatch.fnmatch(probe, pat) for pat in include), f"{src} 进了镜像，但不在 build-triggers.json 里"
    assert {"Dockerfile", ".dockerignore"} <= set(include)


def test_dockerignore_lets_in_what_the_dockerfile_copies():
    allowed = [line[1:].rstrip("/") for line in (ROOT / ".dockerignore").read_text().splitlines()
               if line.startswith("!")]
    for line in (ROOT / "Dockerfile").read_text().splitlines():
        parts = line.split()
        if parts and parts[0] == "COPY" and not any(p.startswith("--from") for p in parts):
            for src in parts[1:-1]:
                assert src.rstrip("/") in allowed, f".dockerignore 把 {src} 挡在外面了"
