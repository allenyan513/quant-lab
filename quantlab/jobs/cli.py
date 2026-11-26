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
    job = subparsers.add_parser("job", help="每日流水线、截止检查（和云上的任务是同一套代码）")
    add_commands(job.add_subparsers(dest="job_command", required=True))


def add_commands(sub) -> None:
    daily = sub.add_parser("daily", help="每日流水线：更新数据 → 因子 → 评级 → 发布")
    daily.add_argument("--as-of", type=date.fromisoformat, help="评级日（默认：下一个交易日）")
    daily.add_argument("--product", default="grades", help="产品，逗号分开（默认 grades）")
    daily.add_argument("--models", help="只跑这几个版本，逗号分开（默认：这一天的当前版本；别的版本要加 --test）")
    daily.add_argument("--test", action="store_true", help="以测试角色跑：版本号加 -test，不进网站的拉取列表")
    daily.add_argument("--force", action="store_true", help="重跑失败过的模型（已发布的照样不改）")
    daily.set_defaults(func=run_daily)
    sub.add_parser("watchdog", help="截止检查：该发布的没发布就告警").set_defaults(func=run_watchdog)
    rollback = sub.add_parser("rollback", help="把数据目录指回一个旧版本（拿着流水线的锁）")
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
        print(f"参数不对：{e}", file=sys.stderr)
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
                print("流水线正在跑（锁被占着），等它跑完再回退", file=sys.stderr)
                return 1
            Store.rollback(settings.data_root, args.version)
    print(f"数据目录 {settings.data_root} 的当前版本已指回 {args.version}", flush=True)
    return 0


