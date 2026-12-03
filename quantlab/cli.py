"""The command-line entry point: ql. It only dispatches.

Two kinds of commands (Allen 2026-12-03):
- user commands, `ql <command>`: what a teammate does with read-only data (pull data, backtest, try paper trading, study a feature).
  `ql --help` lists only these.
- admin commands, `ql admin <command>`: running production (load and update data, build features, the daily pipeline, migrations),
  fake data, and the extra research tools. Most need write access (.env.prod).

Each package puts register(user, admin) in its own cli.py, adding its commands to one or both, and the list below says where to find them.
To add a command, change that package's cli.py.

Signature of a subcommand handler: (args, settings) -> exit code. Attach it with set_defaults(func=...).
"""
import argparse
import importlib
import sys

from quantlab.core import settings as settings_mod

SUBCOMMANDS = [
    "quantlab.core.cli",              # ql admin store, ql admin fixtures, ql admin db
    "quantlab.data.cli",              # ql data, ql admin data
    "quantlab.features.cli",          # ql features, ql admin features
    "quantlab.research.cli",          # ql study, ql admin study, ql admin lab
    "quantlab.engine.cli",            # ql new, ql backtest, ql admin live
    "quantlab.outputs",               # ql results, ql admin results
    "quantlab.paper",                 # ql paper, ql admin paper
    "quantlab.api.cli",               # ql web
    "quantlab.jobs.cli",              # ql admin job
]


def build_parser(modules=SUBCOMMANDS) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ql", description="QuantLab command line. Operations commands: ql admin --help")
    user = parser.add_subparsers(dest="command", required=True)
    admin = user.add_parser("admin", help="Operations: production data, the daily pipeline, the database, fake data, extra research tools"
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
