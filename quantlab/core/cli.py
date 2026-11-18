"""M0 自带的命令：看和管数据目录的版本，造假数据。也是别的里程碑写 cli.py 的样子（契约 K15）。

    ql store versions                 列出数据版本
    ql store info                     每张表的行数和日期范围
    ql store rollback <版本>          把当前版本指回一个旧版本
    ql fixtures make <目录>           造一个假的数据目录，带几个假的回测目录
    ql fixtures seed [--days 30]      往数据库里造假记录（只在库里还没有模型时）
"""
import sys
from pathlib import Path


def register(subparsers) -> None:
    store = subparsers.add_parser("store", help="数据目录的版本").add_subparsers(dest="store_command", required=True)
    store.add_parser("versions", help="列出数据版本").set_defaults(func=_versions)
    store.add_parser("info", help="每张表的行数和日期范围").set_defaults(func=_info)
    rollback = store.add_parser("rollback", help="把当前版本指回一个旧版本")
    rollback.add_argument("version")
    rollback.set_defaults(func=_rollback)

    fixtures = subparsers.add_parser("fixtures", help="假数据").add_subparsers(dest="fixtures_command", required=True)
    make = fixtures.add_parser("make", help="造一个假的数据目录")
    make.add_argument("root", type=Path)
    make.add_argument("--companies", type=int, default=80)
    make.set_defaults(func=_make)
    seed = fixtures.add_parser("seed", help="往数据库里造假记录")
    seed.add_argument("--days", type=int, default=30)
    seed.set_defaults(func=_seed)


def _versions(args, settings) -> int:
    from quantlab.data.store import Store
    for v in Store.versions(settings.data_root):
        print(f"{'*' if v['current'] else ' '} {v['version']}  {v['created_at'][:19]}  {v['note']}")
    return 0


def _info(args, settings) -> int:
    from quantlab.data.store import Store
    store = Store(settings.data_root)
    print(f"数据目录 {store.root}，版本 {store.version}")
    for name in store.tables():
        i = store.info(name)
        span = f"{i['min_date']} .. {i['max_date']}" if i["min_date"] else ""
        print(f"  {name:<14} {i['rows']:>12,} 行  {i['files']:>3} 个文件  {span}")
    return 0


def _rollback(args, settings) -> int:
    from quantlab.data.store import Store
    Store.rollback(settings.data_root, args.version)
    print(f"当前版本已指回 {args.version}")
    return 0


def _make(args, settings) -> int:
    from quantlab.testing.fixtures import make_runs, make_store
    if (args.root / "CURRENT").exists():
        print(f"{args.root} 已经是一个数据目录，不覆盖", file=sys.stderr)
        return 1
    store = make_store(args.root, companies=args.companies)
    runs = make_runs(store)
    print(f"假数据在 {store.root}（版本 {store.version}），{len(runs)} 个假的回测目录")
    return 0


def _seed(args, settings) -> int:
    from quantlab.core import db
    from quantlab.data.store import Store
    from quantlab.testing.fixtures import seed_database
    db.migrate(settings.db_url())
    store = Store(settings.data_root) if (settings.data_root / "CURRENT").exists() else None
    with db.connect(settings.db_url()) as conn:
        out = seed_database(conn, store, days=args.days)
    print(f"造了 {out['runs']} 条运行记录，{len(out['days'])} 个评级日" if out["runs"] else "库里已经有模型，没有动")
    return 0
