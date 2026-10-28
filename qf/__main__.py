"""python -m qf ...

    data import                      build data/qf/ from the research (P6 / P10), once
    data update [--through D]        bring it forward with FMP, every trading day after 18:00 ET (--rate 250);
                                     snapshots first, writes a clone and swaps it in whole
    data check-caps [--month M]      $10B+ market caps that look wrong and have no verdict yet
    data check-prices [--since D] [--all]   daily closes that jump and come back, no verdict yet ($1B+; --all: any size)
    data backup [--local-only]       snapshot data/qf/ into data/qf_backup/, upload it to R2
    data backups                     the snapshots, local and in R2
    data restore NAME [--to DIR]     download a snapshot from R2 into data/qf_restore/NAME/
    shadow run NAME [--as-of D]      影子账本 (booked here, no broker): a decision at a schedule date, in ledger/NAME/
    shadow mark NAME [--through D]   fill pending orders, mark to the latest session
    shadow status NAME               NAV vs the strategy's backtest and the universe
    shadow check NAME [--date D]     a decision vs the backtest's on the same date (default: the latest)
    ibkr-paper run NAME [--capital C]  IBKR 模拟盘, after 18:00 ET: sync fills, prices since the store, decide (qf/live/daily.py)
    ibkr-paper submit NAME [--yes]   the next session before 15:45 ET: every check, then the orders to IB Gateway
    ibkr-paper sync NAME             fills and order states from IB Gateway
    ibkr-paper status NAME           the sleeve and its newest orders
    backtest NAME --start D --end D  a run in runs/<id>/ with report.md
             [--fill F] [--costs size|none] [--engine loop|fast] [--label L]
    study FACTOR --start D --end D   IC, by year, fifths, decay of one factor (qf/research/factors.py)
             [--universe qf|p6] [--size large|mid|small|all|$300M+|$1B+|$10B+]
    web [--port P] [--no-build]      the local web on http://127.0.0.1:P (web design: issue #84); builds web/dist/ first if stale
    web --dev                        the api with reload and `pnpm --dir web dev` together: pages on http://127.0.0.1:5173

NAME is a strategy's `name` from any file in strategies/. The old names still work:
`paper` = shadow, `daily` = ibkr-paper.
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
    cp = d.add_parser("check-prices")
    cp.add_argument("--since", help="YYYY-MM-DD (default: 30 days before the store's last session)")
    cp.add_argument("--all", action="store_true", help="every company, not only $1B+ (mostly real moves below)")
    bk = d.add_parser("backup")
    bk.add_argument("--local-only", action="store_true")
    d.add_parser("backups")
    rs = d.add_parser("restore")
    rs.add_argument("name")
    rs.add_argument("--to")
    p = sub.add_parser("shadow", aliases=["paper"]).add_subparsers(dest="action", required=True)
    for a in ("run", "mark", "status", "check"):
        x = p.add_parser(a)
        x.add_argument("name")
        if a == "check":
            x.add_argument("--date")
        if a == "run":
            x.add_argument("--as-of")
            x.add_argument("--account", type=float, help="first run only: the account in dollars (default qf.live.paper.ACCOUNT, $1M)")
        if a == "mark":
            x.add_argument("--through")
    dl = sub.add_parser("ibkr-paper", aliases=["daily"]).add_subparsers(dest="action", required=True)
    for a in ("run", "submit", "sync", "status"):
        x = dl.add_parser(a)
        x.add_argument("name")
        if a == "run":
            x.add_argument("--capital", type=float, help="first run only: the sleeve in dollars (default $100k)")
        if a == "submit":
            x.add_argument("--yes", action="store_true", help="do not ask before sending (a schedule)")
    b = sub.add_parser("backtest")
    b.add_argument("name")
    b.add_argument("--start", required=True)
    b.add_argument("--end", required=True)
    b.add_argument("--fill")
    b.add_argument("--costs", choices=["size", "none"], default="size", help="size: P5's cost by market cap; none: gross")
    b.add_argument("--engine", choices=["loop", "fast"], default="loop")
    b.add_argument("--label", default="", help="a note kept with the registry entry")
    st = sub.add_parser("study")
    st.add_argument("factor")
    st.add_argument("--start", required=True)
    st.add_argument("--end", required=True)
    st.add_argument("--universe", choices=["qf", "p6"], default="qf", help="p6: P6's eligible flag and labels (P10)")
    st.add_argument("--size", choices=["large", "mid", "small", "all", "$300M+", "$1B+", "$10B+"], default="large",
                    help="large / mid / small: market-cap rank 1-500 / 501-1500 / 1501-3000 each month; $...+: a floor")
    w = sub.add_parser("web")
    w.add_argument("--port", type=int, default=8000)
    w.add_argument("--dev", action="store_true", help="the api with reload, and the pages live from `pnpm --dir web dev`")
    w.add_argument("--no-build", action="store_true", help="serve web/dist/ as it is, even if web/src/ is newer")
    args = ap.parse_args(argv)
    args.cmd = {"paper": "shadow", "daily": "ibkr-paper"}.get(args.cmd, args.cmd)

    if args.cmd == "data" and args.action == "import":
        from qf.data.importers import quant_stock_selection
        quant_stock_selection.main()
    elif args.cmd == "data" and args.action == "check-caps":
        from qf import DataStore
        from qf.data import caps
        monthly = DataStore().read("monthly")
        month = args.month or monthly["month"].max()
        print(caps.describe(caps.suspects(monthly, month), month))
    elif args.cmd == "data" and args.action == "check-prices":
        import pandas as pd
        from qf import DataStore
        from qf.data import spikes
        store = DataStore()
        since = args.since or pd.Timestamp(store.read("calendar")["date"].max()) - pd.Timedelta(days=spikes.LOOK_BACK)
        monthly = None if args.all else store.read("monthly", columns=["sid", "month", "mcap"])
        s = spikes.suspects(store.read("prices_daily"), since=since, monthly=monthly)
        print(spikes.describe(s, since, None if args.all else spikes.MIN_MCAP))
    elif args.cmd == "data" and args.action == "update":
        from qf.data import backup
        from qf.data.fmp import Client
        from qf.data.update import update
        backup.snapshot()   # the store as it was: restore this if something is wrong after the swap
        with backup.staged() as store:
            update(store=store, through=args.through, client=Client(rate=args.rate))
    elif args.cmd == "data" and args.action == "backup":
        from qf.data import backup
        backup.backup(local_only=args.local_only)
    elif args.cmd == "data" and args.action == "backups":
        from qf.data import backup
        local = sorted(p.name for p in backup.SNAPSHOTS.glob("[!.]*") if p.is_dir())
        print("local (data/qf_backup/):", *local or ["none"], sep="\n  ")
        print("R2:", *backup.remote() or ["none"], sep="\n  ")
    elif args.cmd == "data" and args.action == "restore":
        from qf.data import backup
        backup.restore(args.name, args.to)
    elif args.cmd == "shadow":
        from qf.live import paper
        strat = find_strategy(args.name)
        if args.action == "run":
            dec = paper.run(strat, args.as_of, account=paper.ACCOUNT if args.account is None else args.account)
            orders = dec[dec["order_shares"] != 0] if len(dec) else dec
            print(f"decision written: {len(dec)} companies, {len(orders)} orders -> ledger/{strat.name}/")
        elif args.action == "mark":
            s = paper.mark(strat, args.through)
            print(f"marked through {s.last_marked}: NAV {s.nav:,.2f}, cash {s.cash:,.2f}, "
                  f"{len(s.positions)} positions, pending {s.pending}")
        elif args.action == "check":
            from qf.live.ledger import Ledger
            day = args.date or Ledger(strat.name).decisions()[-1]
            c = paper.check(strat, day)
            same = (c["status"] == "same").mean() if len(c) else 1.0
            print(f"{strat.name} {day}: {same:.1%} of {len(c)} companies the same as the backtest")
            print(c[c["status"] != "same"].to_string() if (c["status"] != "same").any() else "nothing differs")
        else:
            print(json.dumps(paper.status(strat), indent=2, default=str))
    elif args.cmd == "ibkr-paper":
        from qf.live import daily
        from qf.live.ibkr import connect
        strat = find_strategy(args.name)
        book = daily.Book(strat.name)
        if args.action == "status":
            print(json.dumps(daily.status(book), indent=2, default=str))
            return
        if args.action == "run":
            print(json.dumps(daily.run(strat, connect, book=book, capital=args.capital or daily.CAPITAL),
                             indent=2, default=str))
            return
        with connect() as ib:
            if args.action == "sync":
                out = daily.sync(book, ib)
            else:
                orders = book.latest_orders()
                if orders is None:
                    raise SystemExit("还没有订单：先 python -m qf ibkr-paper run " + strat.name)
                for c in daily.checks(book, ib, orders):
                    print(f"{'ok ' if c['ok'] else 'NO '} {c['check']}: {c['detail']}")
                for x in orders["orders"]:
                    print(f"  {x['side']:4} {x['shares']:>6} {x['ticker']:<6} ~${x['shares'] * x['ref_price']:>10,.0f}")
                if not args.yes and input(f"发送 {orders['ref']} 的 {len(orders['orders'])} 笔 "
                                          f"{orders['order_type']} 订单到 {ib.account}？输入 yes: ") != "yes":
                    raise SystemExit("没有发送")
                out = daily.submit(book, ib, by="cli", ref=orders["ref"])
                out = {k: out[k] for k in ("ref", "status", "submitted")} | {
                    "orders": [{k: x.get(k) for k in ("ticker", "side", "shares", "order_id", "status", "errors")}
                               for x in out["orders"]]}
        print(json.dumps(out, indent=2, default=str))
    elif args.cmd == "backtest":
        from qf.backtest import COSTS, run_backtest
        run = run_backtest(find_strategy(args.name), args.start, args.end, costs=COSTS[args.costs](), fill=args.fill,
                           engine=args.engine, label=args.label)
        print(f"runs/{run.id}/report.md")
    elif args.cmd == "study":
        from qf.research.factors import FACTORS, HORIZONS
        from qf.research.ic import SIZES, study
        if args.factor not in FACTORS:
            raise SystemExit(f"no factor {args.factor!r} (found: {', '.join(FACTORS)})")
        s = study(FACTORS[args.factor].score, args.start, args.end, universe=args.universe, label=args.universe,
                  horizons=HORIZONS, name=args.factor)
        f = s.fifths(args.size)
        sizes = tuple(dict.fromkeys((*SIZES, args.size)))     # a $ floor asked for gets its own row too
        print(s.table(universes=sizes).round(4).to_string(), f"\nby year, {args.size}:", s.by_year(args.size).to_string(),
              f"\nfifths, {args.size} (Q5-Q1 NW t {f.attrs['NW t']:.2f}):", f.round(4).to_string(),
              f"\ndecay, {args.size}:", s.decay(args.size).round(4).to_string(),
              f"\nregistry: {s.trials['versions']} versions of {args.factor} studied", sep="\n")
    elif args.cmd == "web":
        import uvicorn
        from qf.api import frontend
        pages = None
        if args.dev:
            pages = frontend.dev_server(args.port)
            print(f"pages (live): http://127.0.0.1:{frontend.DEV_PORT}   api (reload): http://127.0.0.1:{args.port}"
                  "   Ctrl-C stops both", flush=True)
        else:
            why = None if args.no_build else frontend.stale()
            if why:
                print(f"building the pages: {why}", flush=True)
                frontend.build()
            elif not (frontend.WEB / "dist" / "index.html").exists():
                print("web/dist/ is not built: serving the api only")
            print(f"http://127.0.0.1:{args.port}", flush=True)
        try:
            uvicorn.run("qf.api.app:create_app", factory=True, host="127.0.0.1", port=args.port, reload=args.dev,
                        reload_dirs=[str(paths.ROOT / "qf")] if args.dev else None, log_level="warning")
        finally:
            if pages is not None:
                frontend.stop(pages)


if __name__ == "__main__":
    main()
