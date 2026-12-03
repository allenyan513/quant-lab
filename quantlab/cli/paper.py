"""ql paper and ql admin paper: paper trading (the core is quantlab/live/paper.py).

    ql paper enable <strategy>             turn paper trading on in strategies/<strategy>/config.json; it runs every night once merged into main
    ql paper list                          strategies with paper_trade.enabled and their running account
    ql admin paper try <strategy> --from D replay a strategy from a day you pick up to the next open, on this laptop only (nothing is stored)
    ql admin paper run <ID> [--date D]     run one night for a strategy (what the daily pipeline does; needs write access to the bucket)
"""
from datetime import date

from quantlab.data import calendar as cal
from quantlab.live.paper import PaperStrategy, _replay, paper_strategies, read_accounts, running, step


def register(user, admin) -> None:
    p = user.add_parser("paper", help="paper trading: turn it on for a strategy, see the accounts").add_subparsers(
        dest="paper_command", required=True)
    e = p.add_parser("enable", help="turn paper trading on for a strategy (config.json); it runs every night once merged into main")
    e.add_argument("strategy", help="strategy name, a folder under strategies/")
    e.set_defaults(func=_enable)
    p.add_parser("list", help="strategies with paper_trade.enabled and their running account").set_defaults(func=_list)
    a = admin.add_parser("paper", help="paper trading: run a night (the daily pipeline's step), try one on this laptop").add_subparsers(
        dest="paper_command", required=True)
    r = a.add_parser("run", help="run one night for a strategy (what the daily pipeline does; needs write access to the bucket)")
    r.add_argument("strategy", help="strategy ID, e.g. momentum_top20")
    r.add_argument("--date", type=date.fromisoformat, help="D, the next trading day (default: the one due now)")
    r.set_defaults(func=_run_cmd)
    t = a.add_parser("try", help="replay a strategy from a day you pick up to the next open, on this laptop only (nothing is stored)")
    t.add_argument("strategy", help="strategy ID or folder")
    t.add_argument("--from", dest="first", type=date.fromisoformat, required=True, help="first trading day")
    t.set_defaults(func=_try)


def _enable(args, settings) -> int:
    from quantlab.core import console
    from quantlab.engine import registry, strategy_config
    folder = registry.STRATEGIES / args.strategy
    if not (folder / "main.py").is_file():
        console.status(False, f"No strategy {args.strategy}", "(a folder under strategies/ with a main.py)")
        return 1
    changed = strategy_config.set_paper_trade(folder, True)
    console.status(True, f"Paper trading {'turned on' if changed else 'was already on'} for {args.strategy}")
    console.steps([("Commit it:", console.rel(folder / "config.json")),
                   ("Merge it:", "a pull request into dev; it runs every night once released to main"),
                   ("Follow it:", "uv run ql paper list")])
    return 0


def _list(args, settings) -> int:
    for s in paper_strategies():
        acct = running(read_accounts(settings.data_root, s.id))
        where = f"account {acct['id']} since {acct['start']}, segment {acct['segments'][-1]['n']}" if acct else "starts tonight"
        print(f"{s.id}  code {s.code}  {where}")
    return 0


def _run_cmd(args, settings) -> int:
    from quantlab.data import mirror
    from quantlab.data.store import Store
    if mirror.read_only(settings):
        raise SystemExit(f"the source of truth {settings.data_origin} is a read-only endpoint, so nothing could be stored: "
                         "use `ql admin paper try` on a laptop")
    found = {s.id: s for s in paper_strategies()}
    if args.strategy not in found:
        raise SystemExit(f"{args.strategy} does not have paper_trade.enabled; strategies with it: {sorted(found)}")
    day = args.date or cal.grading_day()
    state, detail = step(settings, Store(settings.data_root), found[args.strategy], day)
    print(f"{state}: {detail}")
    return 0


def _try(args, settings) -> int:
    from quantlab.data.store import Store
    from quantlab.engine import registry
    from quantlab.engine.api import resolve_project
    d = resolve_project(args.strategy)
    s = PaperStrategy(d.name, d, registry.code_fingerprint(d) or "")
    day = cal.grading_day()
    print(f"Replaying {s.id} from {args.first} to the open of {day} (paper rules, nothing stored)...")
    st, _ = _replay(Store(settings.data_root), s, args.first, day, None)
    days = st["days"]
    if days:
        first, last = days[0], days[-1]
        print(f"{len(days)} trading days: equity {first['equity']:,.2f} -> {last['equity']:,.2f}; "
              f"{len(st['fills'])} fills; {len(last['positions'])} positions at {last['day']}")
    print(f"Orders for the {day} open: {len(st['open_orders'])}")
    for o in st["open_orders"][:20]:
        print(f"  {o['symbol']:<8} {o['quantity']:>+10g}  {o['tag']}")
    return 0
