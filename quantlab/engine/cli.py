"""命令行：ql new、ql backtest、ql live。

    ql new <名字> "<显示名>" [--description …] [--register-only]   登记一个策略、生成 strategies/<名字>/（registry.py）

    ql backtest <策略> --start 2008-01-01 --end 2026-11-01 [--param k=v …] [--evaluate 12]
    ql live <策略> [--date 2026-11-19] [--param k=v …]        单日运行，不发布，结果在运行目录里

--evaluate 在跑完后调 research.evaluate 的 evaluate_run。
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from quantlab.data import calendar as cal
from quantlab.data.store import Store


def register(subparsers) -> None:
    n = subparsers.add_parser("new", help="新建一个策略：登记进库（后台左边能看到）、生成 strategies/<名字>/")
    n.add_argument("name", help="英文名：小写字母开头，只有小写字母、数字、下划线，比如 news_sentiment")
    n.add_argument("title", help="后台里显示的名字，中文可以，比如 \"新闻情绪选股\"")
    n.add_argument("--description", default="", help="一句话：这个策略想赚什么钱")
    n.add_argument("--register-only", action="store_true", help="strategies/<名字>/ 已经有了，只登记")
    n.set_defaults(func=_new)

    b = subparsers.add_parser("backtest", help="回测一个 QC 写法的策略（strategies/ 下的名字或文件夹）")
    b.add_argument("project", help="策略：strategies/ 下的名字，或带 main.py 的文件夹")
    b.add_argument("--start", type=date.fromisoformat, help="第一天（YYYY-MM-DD）；不给用算法里写的")
    b.add_argument("--end", type=date.fromisoformat, help="最后一天（YYYY-MM-DD）；不给用算法里写的")
    _common(b)
    b.add_argument("--evaluate", type=int, metavar="月数", help="跑完后用尺子评估（例如 12）")
    b.set_defaults(func=_backtest)

    v = subparsers.add_parser("live", help="单日运行（每日生产的那一天），不发布，结果在运行目录里")
    v.add_argument("project", help="策略：strategies/ 下的名字，或带 main.py 的文件夹")
    v.add_argument("--date", type=date.fromisoformat, help="评级日（YYYY-MM-DD）；默认是下一个该评级的交易日")
    _common(v)
    v.set_defaults(func=_live)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--param", action="append", default=[], metavar="k=v", help="算法参数，可以给多个")
    p.add_argument("--run-dir", type=Path, help="运行目录；默认 <数据目录>/runs/<run_id>/")
    p.add_argument("--objects-dir", type=Path, help="object_store 的公共目录；默认 <数据目录>/objects/<策略名>/")
    p.add_argument("--data", type=Path, help="数据目录；默认 QUANTLAB_DATA")


def _params(items: list[str]) -> dict[str, str]:
    out = {}
    for it in items:
        if "=" not in it:
            raise SystemExit(f"--param 要写成 k=v：{it!r}")
        k, v = it.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _report(result) -> int:
    print(f"运行 {result.run_id}：{result.status}")
    print(f"目录：{result.run_dir}")
    for k, v in result.statistics.items():
        print(f"  {k}：{v}")
    if result.error:
        print(f"错误：{result.error}")
        log = Path(result.run_dir) / "log.txt"
        if log.is_file():
            tail = log.read_text(encoding="utf-8").splitlines()[-15:]
            print("日志的最后几行：")
            for line in tail:
                print(f"  {line}")
    return 0 if result.status == "completed" else 1


def _new(args, settings) -> int:
    from quantlab.core import db

    from . import registry
    registry.check_name(args.name)
    folder = registry.STRATEGIES / args.name
    if args.register_only and not (folder / "main.py").is_file():
        print(f"{folder} 里没有 main.py：去掉 --register-only，让它生成", file=sys.stderr)
        return 2
    if not args.register_only and folder.exists():
        print(f"{folder} 已经有了。只想登记它：加 --register-only", file=sys.stderr)
        return 2
    owner, email = registry.git_author()
    if settings.database_url is None:
        print("没有配数据库（QCLAB_DATABASE_URL），登记不了。仓库里的 .env.dev 本来就配好了：别把它盖掉", file=sys.stderr)
        return 2
    with db.connect(settings.db_url()) as conn:
        row = registry.register(conn, args.name, args.title, args.description, owner, email)
    print(f"登记好了：{row['title']}（{row['name']}），作者 {row['owner']}。线上和本机后台的左边都能看到")
    if not args.register_only:
        d = registry.scaffold(args.name, args.title, args.description, owner)
        print(f"生成了 {d}：main.py（量化的四步）、README.md、config.json")
        print(f"先跑一次：uv run ql backtest {args.name} --start 2015-01-01")
    return 0


def _backtest(args, settings) -> int:
    """跑完：登记进库（experiments，kind = backtest，后台的回测页读它）、运行目录传进桶（后台的详情页读它）。
    没配数据库就只写本机的运行目录。指定了 --run-dir（不在数据目录的 runs/ 下）也不登记、不上传。"""
    from quantlab.research import experiments as E

    from .api import run_algorithm

    store = Store(args.data or settings.data_root)
    register = settings.database_url is not None and args.run_dir is None
    run_id = E.new_run_id()
    name = Path(args.project).name
    if register:
        params = {"start": args.start, "end": args.end, "params": _params(args.param), "evaluate": args.evaluate}
        _record(settings, E.record_start, {"run_id": run_id, "kind": "backtest", "name": name, "params": E._jsonable(params),
                                           "code_version": settings.code_version, "data_version": store.version,
                                           "where": "cloud" if settings.execution else "local", "status": "running",
                                           "execution": settings.execution})
    result = run_algorithm(args.project, store=store, start=args.start, end=args.end, params=_params(args.param),
                           run_dir=args.run_dir, objects_dir=args.objects_dir, run_id=run_id)
    code = _report(result)
    summary, error = None, result.error
    if args.evaluate and result.status == "completed":
        try:
            from quantlab.research.evaluate import evaluate_run
            summary = evaluate_run(result.run_dir, store, horizon=args.evaluate)
            print("评估：" + "，".join(f"{k} {v}" for k, v in summary.items() if k != "checks"))
        except (ImportError, ValueError) as e:
            print(f"评估没做成：{e}")
            error, code = f"评估没做成：{e}", 1
    if register:
        failed = result.status != "completed" or error
        # 回测的统计（年化、夏普、最大回撤……）和引擎指纹也存进去，净值曲线另存一张表：后台策略页直接读（2026-11-26）
        from . import registry
        summary = {**(summary or {}), "statistics": dict(result.statistics), "engine": registry.engine_fingerprint()}
        _record(settings, E.record_finish, run_id, "failed" if failed else "completed", E._jsonable(summary),
                error or None)
        curve = registry.curve_of(result.run_dir)
        if curve is not None:
            _record(settings, registry.save_curve, run_id, curve)
        from quantlab.data import mirror
        try:
            mirror.upload(settings, result.run_dir)
        except Exception as e:  # noqa: BLE001 —— 传不上去只提醒，回测本身做完了
            print(f"运行目录没传到正本（{type(e).__name__}: {e}）：后台的详情页看不到图和日志")
    return code


def _record(settings, fn, *args) -> None:
    """登记进库。连不上库只提醒，不让回测失败。"""
    from quantlab.core import db
    try:
        with db.connect(settings.db_url()) as conn:
            fn(conn, *args)
    except Exception as e:  # noqa: BLE001
        print(f"没登记进库（{type(e).__name__}: {e}）：后台的回测页看不到这次回测")


def _live(args, settings) -> int:
    from .api import run_algorithm

    day = args.date or cal.grading_day()
    if not cal.is_session(day):
        print(f"{day} 不是交易日")
        return 1
    store = Store(args.data or settings.data_root)
    result = run_algorithm(args.project, store=store, start=day, end=day, params=_params(args.param), live_mode=True,
                           run_dir=args.run_dir, objects_dir=args.objects_dir)
    return _report(result)
