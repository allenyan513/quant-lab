"""命令行的入口：ql。这里只做分发（契约 K15）。

每个里程碑在自己的包里放一个 cli.py，里面有 register(subparsers)。下面的列表里写了去哪找；
模块还不存在（那个里程碑还没做）就跳过。加命令不改这个文件，改自己的 cli.py。

子命令的处理函数签名：(args, settings) -> 退出码。用 set_defaults(func=...) 挂上。
"""
import argparse
import importlib
import sys

from quantlab.core import settings as settings_mod

SUBCOMMANDS = [
    "quantlab.core.cli",              # M0：ql store、ql fixtures
    "quantlab.data.cli",              # M1：ql data
    "quantlab.factors.cli",           # M2：ql features
    "quantlab.research.cli",          # M2：ql study
    "quantlab.engine.cli",            # M3：ql backtest、ql live
    "quantlab.products.grades.cli",   # M4：ql grades、ql admin
    "quantlab.api.cli",               # M4：ql web
    "quantlab.jobs.cli",              # M5：ql job
]


def build_parser(modules=SUBCOMMANDS) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ql", description="quant-lab 命令行")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in modules:
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name is None or not (name == e.name or name.startswith(e.name + ".")):
                raise                 # 模块在，是它自己缺了别的依赖：真错误，不能吞掉
            continue                  # 这个里程碑还没做：跳过
        module.register(sub)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    settings = settings_mod.load()
    from quantlab.data import mirror
    mirror.ensure_fresh(settings)          # 本机的数据目录是桶的副本时，先和正本对齐（没配正本什么都不做）
    return args.func(args, settings) or 0


if __name__ == "__main__":
    sys.exit(main())
