"""ql features ...

        ql admin features build --grid D --from 2008-01-02 --to 2026-11-23     daily grid over a span (the monthly grid is copied from it)
        ql admin features build --grid D --date 2026-11-19               compute one day only (the daily pipeline calls the same function)
        ql admin features build ... --only roic,earnings_yield           compute only these features, other feature columns already in the table are kept
        ql admin features build ... --dry-run                            compute and print an overview, do not write the table
    ql admin features build --grid D --from 2008-01-02 --to 2026-11-23 --stage data/stage/features
                                                                     large backfill: compute locally first, one file per
                                                                     year
    ql admin features push data/stage/features                       then upload in one go (takes the lock, one data version)
    ql features list                                                 registered features and descriptions
"""
import sys
from datetime import date
from pathlib import Path


def register(user, admin) -> None:
    features = admin.add_parser("features", help="Build features (writes the data)").add_subparsers(
        dest="features_command", required=True)
    build = features.add_parser("build", help="Build features and write them into the data directory")
    build.add_argument("--grid", choices=["M", "D"], default="D", help="M = first trading day of each month; D = every day")
    build.add_argument("--date", type=date.fromisoformat, help="Build this one day only")
    build.add_argument("--from", dest="first", type=date.fromisoformat, help="First day (inclusive)")
    build.add_argument("--to", dest="last", type=date.fromisoformat, help="Last day (inclusive)")
    build.add_argument("--only", help="Build only these features, comma-separated")
    build.add_argument("--dry-run", action="store_true", help="Build without writing")
    build.add_argument("--stage", type=Path, help="Large backfill: save one file per year into this directory, without writing the data "
                                                  "directory or the bucket; years already saved are skipped (rerun to resume). "
                                                  "Then upload them all at once with ql admin features push")
    push = features.add_parser("push", help="Write the files saved by --stage into the data directory (into the bucket when the local copy mirrors it), as one data version")
    push.add_argument("stage", type=Path, help="The directory used by ql admin features build --stage")
    push.set_defaults(func=_push)
    build.set_defaults(func=_build)
    user.add_parser("features", help="The features table: which features exist").add_subparsers(
        dest="features_command", required=True).add_parser(
        "list", help="Registered features and their descriptions").set_defaults(func=_list)


def _build(args, settings) -> int:
    from quantlab.data import calendar as cal
    from quantlab.data import mirror
    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store
    from quantlab.features.api import month_starts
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
    for year in years:                       # one segment per year: each takes the lock and commits on its own. If one fails midway, the earlier years are already written; rerun to continue
        part = [d for d in dates if d.year == year]
        with mirror.writing(settings) if not args.dry_run else _nothing():   # when this machine holds a copy of the bucket: take the pipeline lock and write into the master copy
            _build_part(args, settings, part, names, quiet=len(years) > 1)
    return 0


def _build_part(args, settings, dates, names, quiet: bool) -> None:
    import time

    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store
    from quantlab.features.api import build_features, merge_existing, with_month_rows, write_features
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
    df = with_month_rows(portal, df)          # when writing the daily grid, also write the monthly grid on the first day of the month
    version = write_features(store, df, note=f"features {dates[0]}..{dates[-1]} ({args.grid})")
    print(f"{dates[0]} to {dates[-1]}: wrote {len(df):,} rows, data version {version}, {time.monotonic() - t0:.0f} s", flush=True)


def _stage(args, settings, dates, names, years) -> int:
    """Compute locally first: one parquet file per year (the daily grid, plus the monthly grid on the first day of each
    month). Reads data only, takes no lock, does not touch the bucket."""
    import time

    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store
    from quantlab.features.api import build_features, merge_existing, with_month_rows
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
        tmp.rename(out)                                    # rename only after the write finishes: an interruption never leaves half a file
        print(f"{year}: {len(part)} days, {len(df):,} rows, {out.stat().st_size / 1e6:,.0f} MB, "
              f"{time.monotonic() - t0:.0f} s (data version {store.version})", flush=True)
    print(f"All built. Upload with: ql admin features push {args.stage}")
    return 0


def _push(args, settings) -> int:
    """Write the staged results in one go: take the pipeline lock, align with the master copy, merge each year's result
    into the features table by primary key (new overwrites old), and commit only once at the end.
    When this machine holds a copy of the bucket, each file is first uploaded to the bucket (chunked upload) and then
    written locally. If the pipeline is running, it errors; push again after it finishes."""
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
    from quantlab.features.api import feature_names
    names = names or feature_names()
    for on, g in df.groupby("date"):
        u = g[g["in_universe"]]
        cover = "  ".join(f"{n} {u[n].notna().mean():.0%}" for n in names) if len(u) else ""
        print(f"{on.date() if hasattr(on, 'date') else on}  candidates {len(g):>5}  universe {len(u):>5}  {cover}")


def _list(args, settings) -> int:
    from quantlab.features.api import feature_names
    from quantlab.features.registry import FEATURES
    for n in feature_names():
        f = FEATURES[n]
        need = ", ".join(s for s in (f"{f.quarters} quarters" if f.quarters else "", f"{f.bars} daily bars" if f.bars else "") if s)
        print(f"{n:<20} needs {need or '-'}  source: {f.source or '-'}")
        doc = (f.func.__doc__ or "").strip().splitlines()
        if doc:
            print(f"{'':<20} {doc[0]}")
        if f.note:
            print(f"{'':<20} differs from the old definition: {f.note}")
    return 0
