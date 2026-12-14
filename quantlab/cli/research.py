"""ql research <name> [--timeout 600]: run strategies/<name>/research.ipynb from top to bottom and save its outputs into it
(quantlab/research/notebook.py). A new strategy's notebook is empty; the `ml` template's trains the model and saves it for
main.py. The research tools of the platform (evaluate a feature or a model, the random baseline) are ql admin study:
quantlab/cli/study.py.
"""
from __future__ import annotations

import argparse

from quantlab.cli import console
from quantlab.cli.common import strategy_name
from quantlab.engine import registry
from quantlab.research.notebook import NotebookError, run


def register(user, admin) -> None:
    r = user.add_parser("research", help="run a strategy's research.ipynb from top to bottom and save its outputs (a strategy with a "
                                         "model trains and saves it there)",
                        epilog="example:\n  uv run ql research rsi_dip", formatter_class=argparse.RawDescriptionHelpFormatter)
    r.add_argument("name", metavar="<name>", help="a strategy under strategies/ with a research.ipynb")
    r.add_argument("--timeout", type=int, default=600, metavar="SECONDS", help="the longest one cell may run (default 600)")
    r.set_defaults(func=_research)


def _research(args, settings) -> int:
    if args.timeout <= 0:
        console.status(False, f"--timeout must be a positive number of seconds, not {args.timeout}")
        return 2
    name = strategy_name(args.name, need="research.ipynb")
    path = registry.STRATEGIES / name / "research.ipynb"
    bar = console.Progress("Research")

    def each(i, total, cell, printed):
        if printed is None:
            bar(i - 1, total, f"cell {i}")
        elif printed:
            bar.clear()
            print(printed.rstrip("\n"))

    print(f"Running {console.rel(path)} ...")
    try:
        ran = run(path, timeout=args.timeout, on_cell=each)
    except NotebookError as e:
        bar.clear()
        console.status(False, "Could not run the notebook", str(e))
        return 1
    finally:
        bar.clear()
    print()
    console.status(ran.ok, f"Research {'done' if ran.ok else 'stopped'}", f"{ran.cells} of {ran.total} code cells, {ran.seconds:.0f} s")
    if ran.error:
        console.fields([("Error", ran.error), ("Fix it in", console.rel(path))])
    console.fields([("Outputs saved in", console.rel(path))])
    if ran.ok:
        console.steps([("Backtest it:", f"uv run ql backtest {name}")])
    return 0 if ran.ok else 1


