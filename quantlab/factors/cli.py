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
    features = subparsers.add_parser("features", help="Universe and features").add_subparsers(
        dest="features_command", required=True)
    build = features.add_parser("build", help="Build features and write them into the data directory")
    build.add_argument("--grid", choices=["M", "D"], default="D", help="M = first trading day of each month; D = every day")
    build.add_argument("--date", type=date.fromisoformat, help="Build this one day only")
    build.add_argument("--from", dest="first", type=date.fromisoformat, help="First day (inclusive)")
    build.add_argument("--to", dest="last", type=date.fromisoformat, help="Last day (inclusive)")
    build.add_argument("--only", help="Build only these factors, comma-separated")
    build.add_argument("--dry-run", action="store_true", help="Build without writing")
    build.add_argument("--stage", type=Path, help="Large backfill: save one file per year into this directory, without writing the data "
                                                  "directory or the bucket; years already saved are skipped (rerun to resume). "
                                                  "Then upload them all at once with ql features push")
    push = features.add_parser("push", help="Write the files saved by --stage into the data directory (into the bucket when the local copy mirrors it), as one data version")
    push.add_argument("stage", type=Path, help="The directory used by ql features build --stage")
    push.set_defaults(func=_push)
    build.set_defaults(func=_build)
    features.add_parser("list", help="Registered factors and their descriptions").set_defaults(func=_list)


def _build(args, settings) -> int:
    from quantlab.data import calendar as cal
    from quantlab.data import mirror
    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store

    from .api import month_starts
    if bool(args.date) == bool(args.first or args.last):
        print("Give either --date or --from/--to", file=sys.stderr)
        return 2
    portal = DataPortal(Store(settings.data_root))
    if args.date:
        dates = [args.date]
    else:
        first = args.first or date(2008, 1, 1)
        last = args.last or portal.session_offset(portal.visible_through, 1)
        dates = month_starts(portal, first, last) if args.grid == "M" else cal.sessions_between(first, last)
    if not dates:
        print("No grading days in this range", file=sys.stderr)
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
        print(f"{dates[0]} to {dates[-1]}: {len(dates)} days, {len(df):,} rows, {time.monotonic() - t0:.0f} s (dry run, nothing written)")
        return
    if names is not None:
        df = merge_existing(portal, df)
    df = with_month_rows(portal, df)          # 写每日网格时，月初那天顺带写月度网格
    version = write_features(store, df, note=f"features {dates[0]}..{dates[-1]} ({args.grid})")
    print(f"{dates[0]} to {dates[-1]}: wrote {len(df):,} rows, data version {version}, {time.monotonic() - t0:.0f} s", flush=True)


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
            print(f"{year}: already built, skipped ({out})")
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
        print(f"{year}: {len(part)} days, {len(df):,} rows, {out.stat().st_size / 1e6:,.0f} MB, "
              f"{time.monotonic() - t0:.0f} s (data version {store.version})", flush=True)
    print(f"All built. Upload with: ql features push {args.stage}")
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
        print(f"No built files in {args.stage}", file=sys.stderr)
        return 1
    t0 = time.monotonic()
    with mirror.writing(settings):
        store = Store(settings.data_root)
        txn = store.begin(f"features backfill: {files[0].stem} … {files[-1].stem} (built locally, pushed at once)")
        try:
            for f in files:
                txn.append("features", pd.read_parquet(f))
                print(f"  {f.stem}: written", flush=True)
            version = txn.commit()
        except BaseException:
            txn.abort()
            raise
    print(f"Pushed: {len(files)} files, data version {version}, {time.monotonic() - t0:.0f} s")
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
        print(f"{on.date() if hasattr(on, 'date') else on}  candidates {len(g):>5}  universe {len(u):>5}  {cover}")


def _list(args, settings) -> int:
    from .api import factor_names
    from .registry import FACTORS
    for n in factor_names():
        f = FACTORS[n]
        need = ", ".join(s for s in (f"{f.quarters} quarters" if f.quarters else "", f"{f.bars} daily bars" if f.bars else "") if s)
        print(f"{n:<20} needs {need or '-'}  source: {f.source or '-'}")
        doc = (f.func.__doc__ or "").strip().splitlines()
        if doc:
            print(f"{'':<20} {doc[0]}")
        if f.note:
            print(f"{'':<20} differs from the old definition: {f.note}")
    return 0
