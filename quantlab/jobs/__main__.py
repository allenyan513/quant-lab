"""python -m quantlab.jobs <daily|watchdog|backtest|maintenance> …：任务的命令行入口（契约 K13）。

参数见 quantlab/jobs/cli.py。和 `ql job …` 是同一套处理函数。
"""
import argparse
import sys

from quantlab.core import settings as settings_mod

from .cli import add_commands


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m quantlab.jobs", description="quant-lab 的云上任务")
    add_commands(parser.add_subparsers(dest="job_command", required=True))
    args = parser.parse_args(argv)
    return args.func(args, settings_mod.load()) or 0


if __name__ == "__main__":
    sys.exit(main())
