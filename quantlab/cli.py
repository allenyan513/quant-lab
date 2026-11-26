"""The command-line entry point: ql. It only dispatches.

Each package puts register(subparsers) in its own cli.py, and the list below says where to find them. To add a command, change that package's cli.py.

Signature of a subcommand handler: (args, settings) -> exit code. Attach it with set_defaults(func=...).
"""
import argparse
import importlib
import sys

from quantlab.core import settings as settings_mod

SUBCOMMANDS = [
    "quantlab.core.cli",              # ql store, ql fixtures
    "quantlab.data.cli",              # ql data
    "quantlab.factors.cli",           # ql features
    "quantlab.research.cli",          # ql study, ql lab
    "quantlab.engine.cli",            # ql backtest, ql live
    "quantlab.outputs",               # ql results
    "quantlab.sweetvaluelab.cli",   # ql grades, ql versions
    "quantlab.api.cli",               # ql web
    "quantlab.jobs.cli",              # ql job
]


def build_parser(modules=SUBCOMMANDS) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ql", description="quant-lab command line")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in modules:
        importlib.import_module(name).register(sub)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    settings = settings_mod.load()
    from quantlab.data import mirror
    mirror.ensure_fresh(settings)          # when the local data directory is a copy of the bucket, first align with the source of truth (does nothing if there is none)
    return args.func(args, settings) or 0


if __name__ == "__main__":
    sys.exit(main())
