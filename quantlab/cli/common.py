"""Helpers shared by the commands that run a strategy (ql backtest, ql research, ql paper, ql admin results try). Not a command group.

    strategy_name(value, need)   the strategy the user meant; the nearest names, and on a terminal a prompt to type it again
    run_options(parser)          --param, --run-dir, --objects-dir, --data: the options of a run of the engine
    parse_params(items)          ["k=v", ...] -> {"k": "v"}
    report_run(result, kind)     a finished run: status line, statistics, on failure the error and the log's last lines, where it is
"""
from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

from quantlab.cli import console


def strategy_name(value: str, need: str = "main.py", ask=input) -> str:
    """The strategy the user meant (P3 of the course: bad input gets a clear message and a re-prompt, never a crash).
    A name under strategies/ whose folder has `need`, or (for main.py) a folder path that has one. Otherwise: the nearest names,
    then on a terminal a prompt to type it again (an empty line or Ctrl-C stops); off a terminal, exit 2 with the message."""
    from quantlab.engine import registry
    while True:
        if (registry.STRATEGIES / value / need).is_file() or (need == "main.py" and (Path(value) / need).is_file()):
            return value
        names = sorted(p.parent.name for p in registry.STRATEGIES.glob(f"*/{need}"))
        near = difflib.get_close_matches(value, names, n=3)
        if (registry.STRATEGIES / value).is_dir():
            why = f"strategies/{value}/ has no {need}"
        else:
            why = f"no strategy {value!r}" + (f": did you mean {', '.join(near)}?" if near else "")
        print(f"✗ {why}", file=sys.stderr)
        print(f"  Strategies with a {need}: {', '.join(names) or '(none yet: uv run ql new <name>)'}", file=sys.stderr)
        if not sys.stdin.isatty():
            raise SystemExit(2)
        try:
            value = ask("Strategy name (empty to stop): ").strip()
        except (EOFError, KeyboardInterrupt):
            value = ""
        if not value:
            raise SystemExit(2)


def run_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--param", action="append", default=[], metavar="k=v", help="algorithm parameter; may be given more than once")
    p.add_argument("--run-dir", type=Path, help="run directory; defaults to <data dir>/runs/<run_id>/")
    p.add_argument("--objects-dir", type=Path, help="shared object_store directory; defaults to <data dir>/objects/<strategy>/")
    p.add_argument("--data", type=Path, help="data directory; defaults to QUANTLAB_DATA")


def parse_params(items: list[str]) -> dict[str, str]:
    out = {}
    for it in items:
        if "=" not in it:
            raise SystemExit(f"--param must look like k=v: {it!r}")
        k, v = it.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def report_run(result, kind: str, link: str | None = None) -> int:
    """Status line, the statistics, on failure the error and the last lines of the log, and last where to find the run
    (quantlab/cli/console.py: where things are always comes last, right above the prompt)."""
    ok = result.status == "completed"
    console.status(ok, f"{kind} {result.status}", result.run_id)
    console.fields(list(result.statistics.items()), right=True)
    if result.error:
        console.fields([("Error", result.error)])
        log = Path(result.run_dir) / "log.txt"
        if log.is_file():
            console.lines("Last lines of the log", log.read_text(encoding="utf-8").splitlines()[-15:])
    html = Path(result.run_dir) / "report.html"
    console.fields([("Folder", console.rel(result.run_dir, folder=True)),
                    ("Report", console.rel(html) if html.is_file() else None, "(open it in a browser: no server needed)"),
                    ("Dashboard", link, "(needs ./scripts/dev.sh running)")])
    return 0 if ok else 1
