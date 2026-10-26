"""python -m qf ...

    data import                      build data/qf/ from the research (P6 / P10), once
    data update [--through D]        bring it forward with FMP (~2 hours a month)
    data check-caps [--month M]      $10B+ market caps that look wrong and have no verdict yet
    paper run NAME [--as-of D]       a decision at a schedule date, written to ledger/NAME/
    paper mark NAME [--through D]    fill pending orders, mark to the latest session
    paper status NAME                NAV vs the strategy's backtest and the universe
    backtest NAME --start D --end D  a run in runs/<id>/ with report.md

NAME is a strategy's `name` from any file in strategies/.
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import pkgutil

from qf import paths


def strategies() -> dict:
    """Every Strategy subclass in strategies/*.py, by its `name`."""
    from qf.strategy.base import Strategy
    found = {}
    for mod in pkgutil.iter_modules([str(paths.ROOT / "strategies")]):
        m = importlib.import_module(f"strategies.{mod.name}")
        for _, cls in inspect.getmembers(m, inspect.isclass):
            if issubclass(cls, Strategy) and cls is not Strategy and cls.__module__ == m.__name__:
                found[cls.name] = cls
    return found


def find_strategy(name: str):
    found = strategies()
    if name not in found:
        raise SystemExit(f"no strategy named {name!r} in strategies/ (found: {', '.join(sorted(found))})")
    return found[name]()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m qf")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("data").add_subparsers(dest="action", required=True)
    d.add_parser("import")
    up = d.add_parser("update")
    up.add_argument("--through")
    up.add_argument("--rate", type=int, default=120, help="FMP requests a minute (the plan's 300 is shared)")
    cc = d.add_parser("check-caps")
    cc.add_argument("--month", help="YYYY-MM (default: the store's newest month)")
    p = sub.add_parser("paper").add_subparsers(dest="action", required=True)
    for a in ("run", "mark", "status"):
        x = p.add_parser(a)
        x.add_argument("name")
        if a == "run":
            x.add_argument("--as-of")
            x.add_argument("--account", type=float, default=100_000.0)
        if a == "mark":
            x.add_argument("--through")
    b = sub.add_parser("backtest")
    b.add_argument("name")
    b.add_argument("--start", required=True)
    b.add_argument("--end", required=True)
    b.add_argument("--fill")
    args = ap.parse_args(argv)

    if args.cmd == "data" and args.action == "import":
        from qf.data.importers import quant_stock_selection
        quant_stock_selection.main()
    elif args.cmd == "data" and args.action == "check-caps":
        from qf import DataStore
        from qf.data import caps
        monthly = DataStore().read("monthly")
        month = args.month or monthly["month"].max()
        print(caps.describe(caps.suspects(monthly, month), month))
    elif args.cmd == "data":
        from qf.data.fmp import Client
        from qf.data.update import update
        update(through=args.through, client=Client(rate=args.rate))
    elif args.cmd == "paper":
        from qf.live import paper
        strat = find_strategy(args.name)
        if args.action == "run":
            dec = paper.run(strat, args.as_of, account=args.account)
            orders = dec[dec["order_shares"] != 0] if len(dec) else dec
            print(f"decision written: {len(dec)} companies, {len(orders)} orders -> ledger/{strat.name}/")
        elif args.action == "mark":
            s = paper.mark(strat, args.through)
            print(f"marked through {s.last_marked}: NAV {s.nav:,.2f}, cash {s.cash:,.2f}, "
                  f"{len(s.positions)} positions, pending {s.pending}")
        else:
            print(json.dumps(paper.status(strat), indent=2, default=str))
    elif args.cmd == "backtest":
        from qf.backtest import run_backtest
        run = run_backtest(find_strategy(args.name), args.start, args.end, fill=args.fill)
        print(f"runs/{run.id}/report.md")


if __name__ == "__main__":
    main()
