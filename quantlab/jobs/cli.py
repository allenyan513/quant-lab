"""任务的命令行。两个入口用同一套参数和处理函数：

    python -m quantlab.jobs <任务> …      命令行入口
    ql job <任务> …                       本地手动跑
    云上不走命令行：服务的 /tasks/… 接口调同样的函数（quantlab/jobs/http.py）

    daily [--as-of YYYY-MM-DD] [--product grades] [--models v4,v5] [--test] [--force]
        每日流水线。不带参数：给下一个交易日评级（定时触发的就是这个）。--as-of：补跑过去的某一天。
        结束时打印一行 JSON（jobs.daily.outcome）。退出码：当前版本失败是 1，其余（含"FMP 还没到齐""上一次还在跑"）是 0。
    watchdog
        截止检查：下一个交易日的当前版本还没发布就告警。有问题时退出码 1。
    rollback <版本>
        把数据的 CURRENT 指回一个旧版本（有正本时改的是正本），拿着流水线的锁：流水线正在跑时不回退。
"""
import sys
from datetime import date


def register(subparsers) -> None:
    job = subparsers.add_parser("job", help="Daily pipeline and deadline check (same code as the cloud jobs)")
    add_commands(job.add_subparsers(dest="job_command", required=True))


def add_commands(sub) -> None:
    daily = sub.add_parser("daily", help="Daily pipeline: update data -> features -> grades -> publish")
    daily.add_argument("--as-of", type=date.fromisoformat, help="Grading day (default: the next trading day)")
    daily.add_argument("--product", default="grades", help="Products, comma-separated (default: grades)")
    daily.add_argument("--models", help="Only run these versions, comma-separated (default: the current version for the day; others need --test)")
    daily.add_argument("--test", action="store_true", help="Run in the test role: version gets a -test suffix and stays out of the website's pull list")
    daily.add_argument("--force", action="store_true", help="Rerun models that failed (published ones still never change)")
    daily.set_defaults(func=run_daily)
    sub.add_parser("watchdog", help="Deadline check: alert when something due is not published").set_defaults(func=run_watchdog)
    rollback = sub.add_parser("rollback", help="Point the data directory back to an older version (holds the pipeline lock)")
    rollback.add_argument("version")
    rollback.set_defaults(func=run_rollback)


def _split(text):
    return [x.strip() for x in text.split(",") if x.strip()] if text else None


def run_daily(args, settings, deps=None) -> int:
    from .daily import run
    deps = deps or _real(settings)
    try:
        outcome = run(deps, as_of=args.as_of, products=_split(args.product) or ["grades"], models=_split(args.models),
                      test=args.test, force=args.force)
    except ValueError as e:                     # 参数不对：比如 --as-of 不是交易日
        print(f"Bad arguments: {e}", file=sys.stderr)
        return 2
    print(outcome.to_json(), flush=True)
    return outcome.exit_code()


def run_watchdog(args, settings, deps=None) -> int:
    from quantlab.sweetvaluelab.watchdog import check
    deps = deps or _real(settings)
    return 1 if check(deps) else 0


def _real(settings):
    """真实现：先把数据库迁移到最新（服务和任务启动时都做；加锁，只有一个真的执行），再装配各步。"""
    from quantlab.core import db

    from .steps import real_deps
    db.migrate(settings.db_url())
    return real_deps(settings)


def run_rollback(args, settings, connect=None) -> int:
    from functools import partial

    from quantlab.contracts.errors import QuantLabError
    from quantlab.core import db
    from quantlab.data import mirror
    from quantlab.data.store import Store

    from .daily import PIPELINE_LOCK
    connect = connect or partial(db.connect, settings.db_url())
    if mirror.enabled(settings):                     # 有正本：改正本的 CURRENT
        try:
            mirror.rollback(settings, args.version, connect)
        except QuantLabError as e:
            print(str(e), file=sys.stderr)
            return 1
    else:
        with connect() as conn, db.advisory_lock(conn, PIPELINE_LOCK) as got:
            if not got:
                print("The pipeline is running (lock held); roll back after it finishes", file=sys.stderr)
                return 1
            Store.rollback(settings.data_root, args.version)
    print(f"Data directory {settings.data_root} now points back to version {args.version}", flush=True)
    return 0


