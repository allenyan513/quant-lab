"""命令行的入口：ql。这里只做分发。

每个包在自己的 cli.py 里放 register(subparsers)，下面的列表里写了去哪找。加命令改那个包的 cli.py。

子命令的处理函数签名：(args, settings) -> 退出码。用 set_defaults(func=...) 挂上。
"""
import argparse
import importlib
import sys

from quantlab.core import settings as settings_mod

SUBCOMMANDS = [
    "quantlab.core.cli",              # ql store、ql fixtures
    "quantlab.data.cli",              # ql data
    "quantlab.factors.cli",           # ql features
    "quantlab.research.cli",          # ql study、ql lab
    "quantlab.engine.cli",            # ql backtest、ql live
    "quantlab.outputs",               # ql results
    "quantlab.sweetvaluelab.cli",   # ql grades、ql versions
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
    mirror.ensure_fresh(settings)          # 本机的数据目录是桶的副本时，先和正本对齐（没配正本什么都不做）
    return args.func(args, settings) or 0


if __name__ == "__main__":
    sys.exit(main())
