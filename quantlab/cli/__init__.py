"""The command-line entry point: ql. It only dispatches.

Two kinds of commands (Allen 2026-12-03):
- user commands, `ql <command>`: the four steps a teammate takes with read-only data (trimmed 2026-12-03), and `ql --help` lists only these:
      data      ql data pull, ql data status
      research  none: notebooks and their own code
      strategy  ql new <name>, ql backtest run <name>, ql backtest list, ql backtest show <run_id>
      paper     ql paper enable <name>, ql paper list
- admin commands, `ql admin <command>`: running production (load and update data, build features, the daily pipeline, migrations),
  fake data, the local server (ql admin web, which ./scripts/dev.sh starts), and the research tools. Most need write access (.env.prod).

The whole command line lives in this folder (2026-12-03), one file per group of commands. Each file has register(user, admin), adding its
commands to one tree or both, and handlers that only read the arguments, call the core code (quantlab/data, engine, research, ...) and
print. Core code never imports quantlab.cli. To add a command, change the file of its group; a new file goes into SUBCOMMANDS.

Signature of a subcommand handler: (args, settings) -> exit code. Attach it with set_defaults(func=...).
"""
import argparse
import importlib
import sys

from quantlab.core import settings as settings_mod

SUBCOMMANDS = [
    "quantlab.cli.core",              # ql admin store, ql admin fixtures, ql admin db
    "quantlab.cli.data",              # ql data, ql admin data
    "quantlab.cli.features",          # ql admin features
    "quantlab.cli.research",          # ql admin study
    "quantlab.cli.lab",               # ql admin lab
    "quantlab.cli.engine",            # ql new, ql backtest run, ql admin live
    "quantlab.cli.results",           # ql admin results
    "quantlab.cli.paper",             # ql paper, ql admin paper
    "quantlab.cli.web",               # ql admin web
    "quantlab.cli.jobs",              # ql admin job
]


def build_parser(modules=SUBCOMMANDS) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ql", description="QuantLab command line. Operations commands: ql admin --help")
    user = parser.add_subparsers(dest="command", required=True)
    admin = user.add_parser("admin", help="Operations: production data, the daily pipeline, the database, fake data, the local server, research tools"
                            ).add_subparsers(dest="admin_command", required=True)
    for name in modules:
        importlib.import_module(name).register(user, admin)
    user.choices["admin"] = user.choices.pop("admin")             # list admin last in ql --help
    user._choices_actions.append(user._choices_actions.pop(0))
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    settings = settings_mod.load()
    from quantlab.data import mirror
    mirror.ensure_fresh(settings)          # when the local data directory is a copy of the bucket, first align with the source of truth (does nothing if there is none)
    return args.func(args, settings) or 0


if __name__ == "__main__":
    sys.exit(main())
