"""ql features …。

    ql features build --grid M --from 2008-01-01 --to 2026-11-01     月度网格，整段重建
    ql features build --grid D --date 2026-11-19                     只算一天（每日流水线调的是同一个函数）
    ql features build ... --only roic,earnings_yield                 只算这几个因子，表里已有的其他因子列保留
    ql features build ... --dry-run                                  只算、打印概况，不写表
    ql features build --grid D --from 2008-01-02 --to 2026-11-23 --stage data/stage/features
                                                                     大范围回补：先在本机算完，每年存一个文件
    ql features push data/stage/features                             再一次性传上去（拿锁，一个数据版本）
    ql features list                                                 登记的因子和说明
"""
import sys
from datetime import date
from pathlib import Path


def register(subparsers) -> None:
    features = subparsers.add_parser("features", help="股票池和因子表").add_subparsers(
        dest="features_command", required=True)
    build = features.add_parser("build", help="算因子表并写入数据目录")
    build.add_argument("--grid", choices=["M", "D"], default="D", help="M = 每月第一个交易日；D = 每天")
    build.add_argument("--date", type=date.fromisoformat, help="只算这一天")
    build.add_argument("--from", dest="first", type=date.fromisoformat, help="起始日（含）")
    build.add_argument("--to", dest="last", type=date.fromisoformat, help="结束日（含）")
    build.add_argument("--only", help="只算这几个因子，逗号分隔")
    build.add_argument("--dry-run", action="store_true", help="只算不写")
    build.add_argument("--stage", type=Path, help="大范围回补：算好的结果每年存一个文件到这个目录，不写数据目录、不碰桶；"
                                                  "已经存好的年份跳过（中断了重跑接着算）。算完用 ql features push 一次性传上去")
    push = features.add_parser("push", help="把 --stage 存下的结果一次性写进数据目录（本机是桶的副本时写进桶），一个数据版本")
    push.add_argument("stage", type=Path, help="ql features build --stage 用的目录")
    push.set_defaults(func=_push)
    build.set_defaults(func=_build)
    features.add_parser("list", help="登记的因子和说明").set_defaults(func=_list)


def _build(args, settings) -> int:
    from quantlab.data import calendar as cal
    from quantlab.data import mirror
    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store

    from .api import month_starts
    if bool(args.date) == bool(args.first or args.last):
        print("要么给 --date，要么给 --from/--to", file=sys.stderr)
        return 2
    portal = DataPortal(Store(settings.data_root))
    if args.date:
        dates = [args.date]
    else:
        first = args.first or date(2008, 1, 1)
        last = args.last or portal.session_offset(portal.visible_through, 1)
        dates = month_starts(portal, first, last) if args.grid == "M" else cal.sessions_between(first, last)
    if not dates:
        print("这个范围里没有评级日", file=sys.stderr)
        return 1
    names = [n.strip() for n in args.only.split(",") if n.strip()] if args.only else None
    years = sorted({d.year for d in dates})
    if args.stage:
        return _stage(args, settings, dates, names, years)
    for year in years:                       # 一年一段：每段单独拿锁、单独提交。中途失败，前面的年份已经写好，重跑接着做
        part = [d for d in dates if d.year == year]
        with mirror.writing(settings) if not args.dry_run else _nothing():   # 本机是桶的副本时：拿流水线的锁，写进正本
            _build_part(args, settings, part, names, quiet=len(years) > 1)
    return 0


def _build_part(args, settings, dates, names, quiet: bool) -> None:
    import time

    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store

    from .api import build_features, merge_existing, with_month_rows, write_features
    t0 = time.monotonic()
    store = Store(settings.data_root)
    portal = DataPortal(store)
    df = build_features(portal, dates, grid=args.grid, names=names)
    if not quiet:
        _summary(df, names)
    if args.dry_run:
        print(f"{dates[0]} 到 {dates[-1]}：{len(dates)} 天，{len(df):,} 行，用时 {time.monotonic() - t0:.0f} 秒（试算，没写）")
        return
    if names is not None:
        df = merge_existing(portal, df)
    df = with_month_rows(portal, df)          # 写每日网格时，月初那天顺带写月度网格
    version = write_features(store, df, note=f"因子表 {dates[0]}..{dates[-1]}（{args.grid}）")
    print(f"{dates[0]} 到 {dates[-1]}：写入 {len(df):,} 行，数据版本 {version}，用时 {time.monotonic() - t0:.0f} 秒", flush=True)


def _stage(args, settings, dates, names, years) -> int:
    """先在本机算完：每年一个 parquet 文件（每日网格，加上月初那天的月度网格）。只读数据，不拿锁、不碰桶。"""
    import time

    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store

    from .api import build_features, merge_existing, with_month_rows
    args.stage.mkdir(parents=True, exist_ok=True)
    store = Store(settings.data_root)
    portal = DataPortal(store)
    for year in years:
        out = args.stage / f"{args.grid}-{year}.parquet"
        if out.exists():
            print(f"{year}：已经算过，跳过（{out}）")
            continue
        t0 = time.monotonic()
        part = [d for d in dates if d.year == year]
        df = build_features(portal, part, grid=args.grid, names=names)
        if names is not None:
            df = merge_existing(portal, df)
        df = with_month_rows(portal, df)
        tmp = out.with_suffix(".tmp")
        df.to_parquet(tmp, index=False)
        tmp.rename(out)                                    # 写完才改名：中断了不会留下半个文件
        print(f"{year}：{len(part)} 天，{len(df):,} 行，{out.stat().st_size / 1e6:,.0f} MB，"
              f"用时 {time.monotonic() - t0:.0f} 秒（数据版本 {store.version}）", flush=True)
    print(f"都算好了。传上去：ql features push {args.stage}")
    return 0


def _push(args, settings) -> int:
    """把暂存的结果一次性写进去：拿流水线的锁、和正本对齐，每年的结果按主键并进因子表（新的覆盖旧的），最后只提交一次。
    本机是桶的副本时，每个文件先传进桶（分块上传）再写本机。流水线正在跑就报错，等它跑完再推。"""
    import time

    import pandas as pd

    from quantlab.data import mirror
    from quantlab.data.store import Store
    files = sorted(args.stage.glob("*.parquet"))
    if not files:
        print(f"{args.stage} 里没有算好的文件", file=sys.stderr)
        return 1
    t0 = time.monotonic()
    with mirror.writing(settings):
        store = Store(settings.data_root)
        txn = store.begin(f"回补因子表：{files[0].stem} … {files[-1].stem}（本机算，一次推上去）")
        try:
            for f in files:
                txn.append("features", pd.read_parquet(f))
                print(f"  {f.stem}：已写入", flush=True)
            version = txn.commit()
        except BaseException:
            txn.abort()
            raise
    print(f"推上去了：{len(files)} 个文件，数据版本 {version}，用时 {time.monotonic() - t0:.0f} 秒")
    return 0


def _nothing():
    from contextlib import nullcontext
    return nullcontext()


def _summary(df, names) -> None:
    from .api import factor_names
    names = names or factor_names()
    for on, g in df.groupby("date"):
        u = g[g["in_universe"]]
        cover = "  ".join(f"{n} {u[n].notna().mean():.0%}" for n in names) if len(u) else ""
        print(f"{on.date() if hasattr(on, 'date') else on}  候选 {len(g):>5}  股票池 {len(u):>5}  {cover}")


def _list(args, settings) -> int:
    from .api import factor_names
    from .registry import FACTORS
    for n in factor_names():
        f = FACTORS[n]
        need = "，".join(s for s in (f"{f.quarters} 个季度" if f.quarters else "", f"{f.bars} 根日线" if f.bars else "") if s)
        print(f"{n:<20} 需要 {need or '-'}  出处：{f.source or '-'}")
        doc = (f.func.__doc__ or "").strip().splitlines()
        if doc:
            print(f"{'':<20} {doc[0]}")
        if f.note:
            print(f"{'':<20} 和旧定义的差别：{f.note}")
    return 0
