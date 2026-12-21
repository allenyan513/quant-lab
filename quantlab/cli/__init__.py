"""The command-line entry point: ql. It only dispatches.

Two kinds of commands (Allen 2026-12-03):
- user commands, `ql <command>`: built around a strategy, the steps a user takes on one laptop, and `ql --help` lists only
  these:
      ql doctor                  is this laptop set up: settings, data, strategies, the notebook runner
      ql data update             fill data/ from FMP with your own key, then keep it up to date
      ql new <name>              a strategy folder that runs as it is: 70% SPY, 30% IEF
      ql list                    the strategies, with their last backtest
      ql research <name>         run strategies/<name>/research.ipynb (the strategy's own research)
      ql backtest <name>         run strategies/<name>/main.py over its dates; statistics here, the full report in report.html
      ql paper / ql live         trade it forward: on simulated money, or on an IBKR paper account through IB Gateway
      ql autostart on            the paper and live nodes come back by themselves after this laptop restarts
- admin commands, `ql admin <command>`: operations (data checks and reviews, build features, the daily pipeline),
  past backtests, paper trading, fake data, and the research tools.

Following https://clig.dev and how git and gh behave: `ql` alone prints the help, the help is grouped by step with examples, an unknown
command gets the nearest ones ("did you mean"), and a strategy name that doesn't exist is asked for again on a terminal (cli/strategy.py).

The whole command line lives in this folder (2026-12-03), one file per command or group, named after it (2026-12-04). Each file has register(user, admin), adding its
commands to one tree or both, and handlers that only read the arguments, call the core code (quantlab/data, engine, research, ...) and
print. Core code never imports quantlab.cli. To add a command, change the file of its group; a new file goes into SUBCOMMANDS.
Two files are helpers, not commands: console.py (the output's shape) and common.py (what the commands that run a strategy share).

Signature of a subcommand handler: (args, settings) -> exit code. Attach it with set_defaults(func=...).
"""
import argparse
import difflib
import importlib
import re
import sys

from quantlab.cli import console
from quantlab.core import settings as settings_mod
from quantlab.core.errors import QuantLabError
from quantlab.data import mirror

SUBCOMMANDS = [                       # one file per command or group, named after it; common.py and console.py are helpers
    "quantlab.cli.doctor",            # ql doctor
    "quantlab.cli.data",              # ql data update/pull/info/versions, ql admin data
    "quantlab.cli.strategy",          # ql new, ql list
    "quantlab.cli.research",          # ql research
    "quantlab.cli.backtest",          # ql backtest, ql admin backtest
    "quantlab.cli.paper",             # ql paper start/list/logs/stop (nodes); ql admin paper try
    "quantlab.cli.live",              # ql live check/start/send/list/logs/stop: a node per strategy on an IBKR paper account
    "quantlab.cli.autostart",         # ql autostart on/off: the nodes come back after this laptop restarts
    "quantlab.cli.results",           # ql admin results (try: one day as the pipeline runs it, unpublished)
    "quantlab.cli.job",               # ql admin job
    "quantlab.cli.features",          # ql admin features
    "quantlab.cli.study",             # ql admin study
    "quantlab.cli.lab",               # ql admin lab
]


ORDER = ("doctor", "data", "new", "list", "research", "backtest", "paper", "live", "autostart", "admin")      # ql --help lists the user commands in the order they are used

STEPS = """The steps, in order:
  1. Set up        uv run ql doctor                 is everything in place? (it says how to fix what isn't)
                   uv run ql data update            fill data/ from FMP with your key (the first time takes hours)
                   uv run ql data info              what it has: each table and the day it reaches
                   uv run ql data review            judge what an update found (it says when something waits)
  2. Write         uv run ql new rsi_dip            a strategy folder that runs as it is
                   uv run ql list                   your strategies and their last backtests
  3. Research      uv run ql research rsi_dip       run its research.ipynb: your notebook for the idea
  4. Backtest      uv run ql backtest rsi_dip       run its main.py: statistics here, the full report in report.html
  5. Paper trade   uv run ql paper start rsi_dip    a background node trades it forward on simulated money, day by day
                   uv run ql paper list             every node and its account (also: ql paper logs, ql paper stop)
  6. Trade live    uv run ql live start rsi_dip     the same node on your IBKR paper account; ql live send sends the orders
  7. Leave it on   uv run ql autostart on           the nodes come back by themselves after this laptop restarts

Each command finds its file in strategies/<name>/ by name: main.py, research.ipynb, config.json.
More: ql <command> --help.  Operations commands: ql admin --help."""

_INVALID = re.compile(r"invalid choice: '([^']*)' \(choose from (.*)\)")


class Parser(argparse.ArgumentParser):
    """argparse with a "did you mean" on an unknown command, as git does (`git statu` -> "The most similar command is status")."""

    def error(self, message):
        m = _INVALID.search(message)
        if m:
            choices = [c.strip(" '") for c in m.group(2).split(",")]
            near = difflib.get_close_matches(m.group(1), choices, n=2)
            message = f"unknown command {m.group(1)!r}" + (f": did you mean {' or '.join(near)}?" if near else "") + \
                      f" (one of {', '.join(choices)})"
        super().error(message)


def build_parser(modules=SUBCOMMANDS) -> argparse.ArgumentParser:
    parser = Parser(prog="ql", description="QuantLab: write a trading strategy, research it in a notebook, backtest it.",
                    epilog=STEPS, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"QuantLab {settings_mod.load().code_version}")
    user = parser.add_subparsers(dest="command", required=True, metavar="<command>")
    admin = user.add_parser("admin", help="Operations: production data, the daily pipeline, fake data, the local server, research tools"
                            ).add_subparsers(dest="admin_command", required=True)
    for name in modules:
        importlib.import_module(name).register(user, admin)
    rank = {name: i for i, name in enumerate(ORDER)}
    user._choices_actions.sort(key=lambda a: rank.get(a.dest, len(ORDER)))
    return parser


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:                           # `ql` alone: the help, not an error (clig.dev)
        build_parser().print_help()
        return 0
    try:
        args = build_parser().parse_args(argv)
        settings = settings_mod.load()
        mirror.ensure_fresh(settings)      # when the local data directory is a copy of the bucket, first align with the source of truth (does nothing if there is none)
        return args.func(args, settings) or 0
    except QuantLabError as e:             # an error the platform raises itself: what went wrong and the fix, not a traceback
        return report(e)


def report(e, out=None) -> int:
    """Print a QuantLabError as `✗ message` and `→ fix` on stderr; exit code 1."""
    out = out or sys.stderr
    console.status(False, str(e), out=out)
    if e.fix:
        print(f"  → {e.fix}", file=out)
    return 1


if __name__ == "__main__":
    sys.exit(main())
