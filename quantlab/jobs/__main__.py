"""python -m quantlab.jobs <start|daily|watchdog|rollback> ...: the command-line entry of the jobs.

See quantlab/cli/jobs.py for the arguments. It uses the same handlers as `ql admin job ...`.
"""
import argparse
import sys

from quantlab.cli.jobs import add_commands
from quantlab.core import settings as settings_mod


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m quantlab.jobs", description="QuantLab cloud jobs")
    add_commands(parser.add_subparsers(dest="job_command", required=True))
    args = parser.parse_args(argv)
    return args.func(args, settings_mod.load()) or 0


if __name__ == "__main__":
    sys.exit(main())
