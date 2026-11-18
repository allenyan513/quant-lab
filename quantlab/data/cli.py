"""ql data：装载、每日更新、检查。

    ql data load [--years 3 | --from D] [--to D] [--symbols A,B] [--batch 200]   首次装载或回填一段历史
    ql data update [--date D] [--no-discover]   把数据更新到 D 的收盘（默认：最后一个已经收盘的交易日）
    ql data status                    数据更新到哪天了，每张表多少行
    ql data check [--date D]          对当前的数据跑一遍检查
"""
import sys
from datetime import date

from quantlab.contracts.errors import DataCheckFailed, DataNotReady


def register(subparsers) -> None:
    data = subparsers.add_parser("data", help="数据仓库：装载、更新、检查").add_subparsers(dest="data_command", required=True)
    load = data.add_parser("load", help="首次装载或回填一段历史")
    load.add_argument("--years", type=int, default=3, help="往回装几年（默认 3）")
    load.add_argument("--from", dest="first", type=date.fromisoformat, help="从哪天开始（给了就不看 --years）")
    load.add_argument("--to", dest="last", type=date.fromisoformat, help="到哪天（默认：最后一个已经收盘的交易日）")
    load.add_argument("--symbols", help="只装这些代码，逗号分隔（FMP 的写法）。试跑用")
    load.add_argument("--batch", type=int, default=200)
    load.set_defaults(func=_load)
    update = data.add_parser("update", help="把数据更新到某个交易日的收盘")
    update.add_argument("--date", type=date.fromisoformat)
    update.add_argument("--no-discover", action="store_true", help="不对全市场的名单，只更新已有的证券（试验仓库用）")
    update.set_defaults(func=_update)
    data.add_parser("status", help="数据更新到哪天了").set_defaults(func=_status)
    check = data.add_parser("check", help="对当前的数据跑一遍检查")
    check.add_argument("--date", type=date.fromisoformat)
    check.set_defaults(func=_check)


def _load(args, settings) -> int:
    from quantlab.data import load as loader
    first = args.first or loader.default_first(args.years)
    only = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
    version = loader.load(settings.data_root, settings, first, args.last, only, batch=args.batch,
                          log=lambda m: print(m, flush=True))        # 立刻输出：装载要跑很久，日志不能憋在缓冲里
    print(f"装载完成，数据版本 {version}")
    return 0


def _update(args, settings) -> int:
    from quantlab.data import load as loader
    from quantlab.data.store import Store
    from quantlab.data.update import update
    day = args.date or loader.last_settled_session()
    try:
        report = update(Store(settings.data_root), day, settings, discover=not args.no_discover)
    except DataNotReady as e:
        print(f"还没准备好：{e}", file=sys.stderr)
        return 2
    except DataCheckFailed as e:
        print(f"检查没通过，没有提交：{e}", file=sys.stderr)
        _print_checks(e.checks)
        return 1
    if not report.rows:
        print(f"数据已经更新到 {report.day}，没有要做的")
        return 0
    print(f"更新到 {report.day}，数据版本 {report.version}；{report.fmp_calls:,} 次调用，{report.fmp_bytes / 1e6:,.1f} MB")
    for table, n in sorted(report.rows.items()):
        print(f"  {table:<14} {n:>10,} 行")
    _print_checks(report.checks)
    if report.issues:
        print(f"  有 {len(report.issues)} 个要人看的问题（新证券、推断的代码变更）")
    return 0


def _status(args, settings) -> int:
    from quantlab.data.store import Store
    from quantlab.data.update import updated_through
    store = Store(settings.data_root)
    print(f"数据目录 {store.root}，版本 {store.version}，更新到 {updated_through(store) or '（空）'}")
    for name in store.tables():
        i = store.info(name)
        span = f"{i['min_date']} .. {i['max_date']}" if i["min_date"] else ""
        print(f"  {name:<14} {i['rows']:>12,} 行  {span}")
    return 0


def _check(args, settings) -> int:
    from quantlab.data.quality import blocking_failures, run_checks
    from quantlab.data.store import Store
    from quantlab.data.update import updated_through
    store = Store(settings.data_root)
    day = args.date or updated_through(store)
    if day is None:
        print("数据仓库是空的", file=sys.stderr)
        return 1
    checks = run_checks(store, day)
    _print_checks(checks)
    return 1 if blocking_failures(checks) else 0


def _print_checks(checks) -> None:
    for c in checks:
        mark = "通过" if c.ok else ("不通过" if c.level == "block" else "提醒")
        print(f"  [{mark}] {c.name}（{'阻断' if c.level == 'block' else '提醒'}）：{c.detail}")
