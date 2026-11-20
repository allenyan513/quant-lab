"""任务的命令行（契约 K13）。两个入口用同一套参数和处理函数：

    python -m quantlab.jobs <任务> …      命令行入口（B 阶段的 launch 用它起子进程）
    ql job <任务> …                       本地手动跑
    云上不走命令行：服务的 /tasks/… 接口调同样的函数（quantlab/jobs/http.py）

    daily [--as-of YYYY-MM-DD] [--product grades] [--models v4,v5] [--test] [--force]
        每日流水线。不带参数：给下一个交易日评级（定时触发的就是这个）。--as-of：补跑过去的某一天。
        结束时打印一行 JSON（jobs.daily.outcome）。退出码：主模型失败是 1，其余（含"FMP 还没到齐""上一次还在跑"）是 0。
    watchdog
        截止检查：下一个交易日的主模型还没发布就告警。有问题时退出码 1。
    probe [--write] [--days 365]
        在真实的桶上验证读的用时；--write 再验证提交、冲突、回退（quantlab/jobs/probe.py）。不碰正式数据。
    stage <目标目录>
        首次装载：把数据目录的当前版本（引用的文件、清单、CURRENT、FMP 流量账本）用硬链接摆到一个空目录，
        再用 gcloud storage rsync 传到桶里。旧版本留下的文件不传。只读数据目录。
    rollback <版本>
        把数据目录的 CURRENT 指回一个旧版本（和 ql store rollback 一样，但在桶上走存储接口，并且拿着流水线的锁，
        流水线正在跑时不回退）。

backtest、maintenance 是 B 阶段的事，还没有做。
"""
import argparse
import sys
from datetime import date
from pathlib import Path


def register(subparsers) -> None:
    job = subparsers.add_parser("job", help="每日流水线、截止检查（和云上的任务是同一套代码）")
    add_commands(job.add_subparsers(dest="job_command", required=True))


def add_commands(sub) -> None:
    daily = sub.add_parser("daily", help="每日流水线：更新数据 → 因子 → 评级 → 发布")
    daily.add_argument("--as-of", type=date.fromisoformat, help="评级日（默认：下一个交易日）")
    daily.add_argument("--product", default="grades", help="产品，逗号分开（默认 grades）")
    daily.add_argument("--models", help="只跑这几个模型，逗号分开（默认：这一天有角色的全部）")
    daily.add_argument("--test", action="store_true", help="以测试角色跑：版本号加 -test，不进网站的拉取列表")
    daily.add_argument("--force", action="store_true", help="重跑失败过的模型（已发布的照样不改）")
    daily.set_defaults(func=run_daily)
    sub.add_parser("watchdog", help="截止检查：该发布的没发布就告警").set_defaults(func=run_watchdog)
    probe = sub.add_parser("probe", help="在真实的桶上验证：读的用时；--write 再验证提交、冲突、回退")
    probe.add_argument("--write", action="store_true", help="在 _probe/ 下建一个小数据目录验证写入（不碰正式数据）")
    probe.add_argument("--days", type=int, default=365, help="读最近多少天的 prices_daily（默认 365）")
    probe.set_defaults(func=_probe)
    stage = sub.add_parser("stage", help="首次装载：把数据目录的当前版本用硬链接摆到一个空目录，准备传到桶里")
    stage.add_argument("target", type=Path, help="空的目标目录，和数据目录放在同一块磁盘上（硬链接不占空间）")
    stage.set_defaults(func=run_stage)
    rollback = sub.add_parser("rollback", help="把数据目录指回一个旧版本（拿着流水线的锁）")
    rollback.add_argument("version")
    rollback.set_defaults(func=run_rollback)
    for name in ("backtest", "maintenance"):
        p = sub.add_parser(name, help="（B 阶段，还没有做）")
        p.add_argument("rest", nargs=argparse.REMAINDER)
        p.set_defaults(func=_not_yet)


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
    from .watchdog import check
    deps = deps or _real(settings)
    return 1 if check(deps) else 0


def _real(settings):
    """真实现：先把数据库迁移到最新（服务和任务启动时都做；加锁，只有一个真的执行），再装配各步。"""
    from quantlab.core import db

    from .steps import real_deps
    db.migrate(settings.db_url())
    return real_deps(settings)


def run_stage(args, settings) -> int:
    from .stage import stage
    out = stage(settings.data_root, args.target)
    print(f"版本 {out['version']}：{out['files']} 个文件、{out['bytes'] / 1e9:.2f} GB 摆在 {args.target}。"
          f"接着按 deploy/cutover.md 第 4 步传到桶里", flush=True)
    return 0


def run_rollback(args, settings, connect=None) -> int:
    from functools import partial

    from quantlab.core import db
    from quantlab.data.store import Store

    from . import gcs
    from .daily import PIPELINE_LOCK
    gcs.install(settings)
    connect = connect or partial(db.connect, settings.db_url())
    with connect() as conn, db.advisory_lock(conn, PIPELINE_LOCK) as got:
        if not got:
            print("流水线正在跑（锁被占着），等它跑完再回退", file=sys.stderr)
            return 1
        Store.rollback(settings.data_root, args.version)
    print(f"数据目录 {settings.data_root} 的当前版本已指回 {args.version}", flush=True)
    return 0


def _probe(args, settings) -> int:
    from .probe import main
    return main(args, settings)


def _not_yet(args, settings) -> int:
    print(f"{args.job_command} 任务是 B 阶段的事，还没有做（docs/milestones/M5-cloud-ops.md 第 9 节）", file=sys.stderr)
    return 2
