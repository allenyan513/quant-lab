"""ql paper and ql admin paper: paper trading (the core is quantlab/live/paper.py).

    ql paper list                          strategies with paper_trade.enabled and their running account
    ql paper try <strategy> --from D       replay a strategy from a day you pick up to the next open, on this laptop only (nothing is stored)
    ql admin paper run <ID> [--date D]     run one night for a strategy (what the daily pipeline does; needs write access to the bucket)
"""
from datetime import date

from quantlab.data import calendar as cal
from quantlab.live.paper import PaperStrategy, _replay, paper_strategies, read_accounts, running, step


def register(user, admin) -> None:
    p = user.add_parser("paper", help="paper trading: strategies with it on, try one on this laptop").add_subparsers(
        dest="paper_command", required=True)
    p.add_parser("list", help="strategies with paper_trade.enabled and their running account").set_defaults(func=_list)
    r = admin.add_parser("paper", help="paper trading: run a night (the daily pipeline's step)").add_subparsers(
        dest="paper_command", required=True).add_parser("run", help="run one night for a strategy (what the daily pipeline does; needs write access to the bucket)")
    r.add_argument("strategy", help="strategy ID, e.g. momentum_top20")
    r.add_argument("--date", type=date.fromisoformat, help="D, the next trading day (default: the one due now)")
    r.set_defaults(func=_run_cmd)
    t = p.add_parser("try", help="replay a strategy from a day you pick up to the next open, on this laptop only (nothing is stored)")
    t.add_argument("strategy", help="strategy ID or folder")
    t.add_argument("--from", dest="first", type=date.fromisoformat, required=True, help="first trading day")
    t.set_defaults(func=_try)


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
                         "use `ql paper try` on a laptop")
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
