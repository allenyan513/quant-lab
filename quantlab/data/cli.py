"""ql data：装载、每日更新、检查。

    ql data load [--years 3 | --from D] [--to D] [--symbols A,B] [--batch 200]   首次装载或回填一段历史
    ql data update [--date D] [--no-discover]   把数据更新到 D 的收盘（默认：最后一个已经收盘的交易日）
    ql data status                    数据更新到哪天了，每张表多少行
    ql data check [--date D]          对当前的数据跑一遍检查
    ql data blocked                   数据更新卡没卡住、卡在哪、怎么放行（读数据库里最近一次检查）
    ql data backfill --from D [--tables ...] [--budget-gb G]   把装载起点以前的历史补进来（能中断后续跑）
    ql data suspects --kind cap|price|split [--from D] [--to D] 列出还没判过的可疑市值、价格，或者卡住更新的拆股
    ql data review --kind cap|price|split --symbol S --from D [--to D] --verdict real|wrong --by NAME [--note T]   记判决
    ql data pull [REMOTE] [--version V] [--tables ...]          把远端的一个版本拉到本地；不给 REMOTE 用配置的正本
    ql data gc [--keep-days 30] [--yes]                         清理旧版本（先列出，加 --yes 才删）
    ql data mine                                                列出自己放在 data/mine/ 的表（quantlab/data/mine.py）
    ql data add-delisted [--from D] [--budget-gb G]             把 FMP 退市名单里美国三大交易所的公司补进来
    ql data catalog [--write FILE]    数据目录的说明：每张表的范围、每年的证券数、已知的偏差
"""
import sys
from datetime import date
from pathlib import Path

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
    data.add_parser("french", help="取一次 Fama-French 因子（Ken French 数据库；表还没有时就是首次回填）").set_defaults(
        func=_french)
    check = data.add_parser("check", help="对当前的数据跑一遍检查")
    check.add_argument("--date", type=date.fromisoformat)
    check.set_defaults(func=_check)

    bf = data.add_parser("backfill", help="把装载起点以前的历史补进来")
    bf.add_argument("--from", dest="first", type=date.fromisoformat, default=date(2006, 1, 1))
    bf.add_argument("--tables", help="逗号分隔：prices,actions,caps,statements,annual,earnings,ratings,sectors,fx（默认全部）")
    bf.add_argument("--budget-gb", type=float, help="这次最多用多少 GB 流量，到了就停（下次接着做）")
    bf.add_argument("--symbols", help="只补这些代码，逗号分隔。试跑用")
    bf.add_argument("--batch", type=int, default=200)
    bf.set_defaults(func=_backfill)
    bl = data.add_parser("blocked", help="数据更新卡没卡住、卡在哪、怎么放行")
    bl.set_defaults(func=_blocked)
    sus = data.add_parser("suspects", help="还没判过的可疑市值、价格，或者卡住更新的拆股")
    sus.add_argument("--kind", choices=["cap", "price", "split"], required=True,
                     help="split：最近一次拆股检查卡住、还没判过的拆股（要数据库）")
    sus.add_argument("--from", dest="first", type=date.fromisoformat)
    sus.add_argument("--to", dest="last", type=date.fromisoformat)
    sus.set_defaults(func=_suspects)
    rv = data.add_parser("review", help="记一条（或一段日子的）判决")
    rv.add_argument("--kind", choices=["cap", "price", "split"], required=True, help="split：对不上的拆股，--from 填拆股日")
    rv.add_argument("--symbol", required=True)
    rv.add_argument("--from", dest="first", type=date.fromisoformat, required=True)
    rv.add_argument("--to", dest="last", type=date.fromisoformat)
    rv.add_argument("--verdict", choices=["real", "wrong"], required=True)
    rv.add_argument("--by", required=True)
    rv.add_argument("--note", default="")
    rv.set_defaults(func=_review)
    pl = data.add_parser("pull", help="把远端的一个版本拉到本地")
    pl.add_argument("remote", nargs="?", help="gs://<桶名>[/<前缀>]、线上服务的地址 https://…，或一个数据目录；"
                    "不给用 QUANTLAB_DATA_ORIGIN")
    pl.add_argument("--version")
    pl.add_argument("--tables", help="只拉这几张表，逗号分隔")
    pl.set_defaults(func=_pull)
    m = data.add_parser("mine", help="列出自己放在 data/mine/ 的表")
    m.set_defaults(func=_mine)
    g = data.add_parser("gc", help="清理旧版本")
    g.add_argument("--keep-days", type=int, default=30)
    g.add_argument("--yes", action="store_true", help="真的删（不加只列出来）")
    g.set_defaults(func=_gc)
    ad = data.add_parser("add-delisted", help="把 FMP 退市名单里美国三大交易所的公司补进来")
    ad.add_argument("--from", dest="first", type=date.fromisoformat, default=date(2006, 1, 1))
    ad.add_argument("--budget-gb", type=float, help="这次最多用多少 GB 流量，到了就停（下次接着做）")
    ad.add_argument("--symbols", help="只补这些代码，逗号分隔。试跑用")
    ad.add_argument("--batch", type=int, default=200)
    ad.set_defaults(func=_add_delisted)
    cat = data.add_parser("catalog", help="数据目录的说明：每张表的范围、每年的证券数、已知的偏差")
    cat.add_argument("--write", type=Path, help="写到这个文件（Markdown），不给就打印")
    cat.set_defaults(func=_catalog)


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


def _french(args, settings, get=None) -> int:
    """下载、比对、有变化就提交一个新版本。known_date 是数据更新到的那个交易日。get：测试时传假的下载函数。"""
    from quantlab.data.ingest import Context, french
    from quantlab.data.store import Store
    from quantlab.data.update import updated_through
    store = Store(settings.data_root)
    day = updated_through(store)
    if day is None:
        print("数据仓库是空的。先做首次装载：ql data load", file=sys.stderr)
        return 1
    txn = store.begin(note=f"Fama-French 因子（{day}）")
    ctx = Context(store=store, txn=txn, fmp=None, day=day)
    try:
        french.ingest(ctx, get or french.download)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    print(f"数据版本 {version}；写了 {ctx.rows.get('ff_factors', 0):,} 行")
    for i in ctx.issues:
        print(f"  要人看：{i['kind']} {i['detail']}")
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


def _split(text: str | None) -> list[str] | None:
    return [x.strip() for x in text.split(",") if x.strip()] if text else None


def _backfill(args, settings) -> int:
    from quantlab.data.backfill import TABLES, backfill
    tables = tuple(_split(args.tables) or TABLES)
    report = backfill(settings.data_root, settings, args.first, tables, batch=args.batch, budget_gb=args.budget_gb,
                      only=_split(args.symbols), log=lambda m: print(m, flush=True))
    print(f"数据版本 {report.version}")
    for t in tables:
        print(f"  {t:<11} 这次做了 {report.done.get(t, 0):>6,} 只，写了 {report.rows.get(t, 0):>12,} 行，还剩 {report.left.get(t, 0):,} 只")
    if report.stopped:
        print(f"没做完：{report.stopped}。重跑同一条命令接着做")
        return 3
    return 0


def _suspects(args, settings) -> int:
    from quantlab.data.quality import DbReviews, MemoryReviews, describe_suspects, suspects
    from quantlab.data.store import Store
    reviews = MemoryReviews()
    if settings.database_url:
        from functools import partial

        from quantlab.core import db
        reviews = DbReviews(partial(db.connect, settings.database_url))
    else:
        print("（没有配数据库，判过的也会列出来）", file=sys.stderr)
    if args.kind == "split":
        if not settings.database_url:
            print("卡住的拆股记在数据库里（data_checks），要配 QCLAB_DATABASE_URL", file=sys.stderr)
            return 1
        from quantlab.core import db
        from quantlab.data.quality import pending_splits
        with db.connect(settings.database_url) as conn:
            print(describe_suspects(pending_splits(conn, reviews), "split"))
        return 0
    s = suspects(Store(settings.data_root), args.kind, reviews, first=args.first, last=args.last)
    print(describe_suspects(s, args.kind))
    return 0


def _blocked(args, settings) -> int:
    from quantlab.core import db
    from quantlab.data.quality import blocked, describe_blocked
    if not settings.database_url:
        print("没有配数据库（QCLAB_DATABASE_URL）", file=sys.stderr)
        return 1
    from datetime import datetime

    from quantlab.core import NY
    from quantlab.jobs.schedule import describe_release, release_plan
    with db.connect(settings.database_url) as conn:
        b = blocked(conn)
        plan = None if b is None else release_plan(conn, datetime.now(NY))
    print(describe_blocked(b))
    if plan is not None:
        print(describe_release(plan, b["pending"], any(c["fix"] == "code" for c in b["checks"])))
    return 0 if b is None else 2


def _review(args, settings) -> int:
    from quantlab.core import db
    from quantlab.data.quality import set_verdict_range, sids_of
    from quantlab.data.store import Store
    if not settings.database_url:
        print("没有配数据库（QCLAB_DATABASE_URL）", file=sys.stderr)
        return 1
    sid = sids_of(Store(settings.data_root), [args.symbol]).get(args.symbol)
    if sid is None:
        print(f"找不到代码 {args.symbol}", file=sys.stderr)
        return 1
    with db.connect(settings.database_url) as conn:
        n = set_verdict_range(conn, args.kind, sid, args.first, args.last or args.first, args.verdict, args.by, args.note)
    print(f"{args.symbol}（sid {sid}）记了 {n} 个交易日的判决：{args.verdict}")
    return 0


def _pull(args, settings) -> int:
    from quantlab.data import mirror
    from quantlab.data.sync import pull
    remote = args.remote or settings.data_origin
    if not remote:
        print("没有远端：给一个 REMOTE，或者在 .env 里配 QUANTLAB_DATA_ORIGIN", file=sys.stderr)
        return 2
    report = pull(remote, settings.data_root, args.version, _split(args.tables))
    if remote == settings.data_origin:          # 拉的就是正本：记下来，以后用到别的文件（模型、运行目录）也从它下载
        (Path(settings.data_root) / mirror.MARK).write_text(remote + "\n")
    print(f"拉到版本 {report.version}：下载 {report.downloaded:,} 个文件（{report.bytes / 1e6:,.1f} MB），"
          f"本地已有 {report.skipped:,} 个")
    return 0


def _mine(args, settings) -> int:
    from quantlab.data import mine
    tables = mine.names(settings.data_root)
    where = mine.folder(settings.data_root)
    if not tables:
        print(f"{where} 里还没有表。写一张：quantlab.data.mine.save(\"名字\", df, settings.data_root)，"
              "约定见 quantlab/data/mine.py 开头")
        return 0
    print(f"{where}：")
    for t in tables:
        span = f"{t['first']:%Y-%m-%d} 到 {t['last']:%Y-%m-%d}" if t["first"] is not None else "—"
        print(f"  {t['name']}：{t['rows']:,} 行，{span}，列 {', '.join(t['columns'])}")
    return 0


def _gc(args, settings) -> int:
    from quantlab.data.sync import gc
    report = gc(settings.data_root, keep_days=args.keep_days, yes=args.yes)
    print(f"保留 {len(report.keep)} 个版本；{'删了' if report.deleted else '要删'} {len(report.drop_manifests)} 个版本、"
          f"{len(report.drop_files):,} 个数据文件（{report.bytes / 1e6:,.1f} MB）")
    for rel in report.drop_files[:20]:
        print(f"  {rel}")
    if not report.deleted and (report.drop_files or report.drop_manifests):
        print("加 --yes 才真的删")
    return 0


def _catalog(args, settings) -> int:
    from quantlab.data.quality import describe_store
    from quantlab.data.store import Store
    text = describe_store(Store(settings.data_root))
    if args.write:
        args.write.write_text(text)
        print(f"写到了 {args.write}")
    else:
        print(text)
    return 0


def _add_delisted(args, settings) -> int:
    from quantlab.data.backfill import add_delisted
    r = add_delisted(settings.data_root, settings, args.first, batch=args.batch, budget_gb=args.budget_gb,
                     only=_split(args.symbols), log=lambda m: print(m, flush=True))
    print(f"数据版本 {r.version}；补了 {r.added:,} 只，还剩 {r.left:,} 只没做")
    for why, n in sorted(r.skipped.items(), key=lambda kv: -kv[1]):
        print(f"  没收：{why} {n:,} 只")
    for t, n in sorted(r.rows.items()):
        print(f"  写了 {t:<14} {n:>12,} 行")
    if r.examples:
        print("  例子：" + "、".join(r.examples))
    if r.stopped:
        print(f"没做完：{r.stopped}。重跑同一条命令接着做")
        return 3
    return 0
