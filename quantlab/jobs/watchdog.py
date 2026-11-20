"""截止检查（docs/milestones/M5-cloud-ops.md 第 4 节）：到点了该有的东西有没有。

GitHub Actions 每晚 02:30 UTC（冬令时美东 21:30）调一次 /tasks/watchdog（.github/workflows/daily.yml）。网站在
UTC 03:00 重建页面，所以那时还没发布就要人来看。每个问题打一行告警（alerts.fire("deadline", …)），
有问题时那次 Actions 运行失败，GitHub 发邮件。
"""
from collections.abc import Sequence
from datetime import datetime

from quantlab.core import runs
from quantlab.core.log import log
from quantlab.data.calendar import grading_day, prev_session

from . import alerts

PRODUCTS_WITH_PRIMARY = ("grades",)          # 有主模型、要按时发布的产品；短期评级上线后加 grades_short


def check(deps, now: datetime | None = None, products: Sequence[str] = PRODUCTS_WITH_PRIMARY) -> list[str]:
    """返回问题列表（空 = 正常），每个问题同时触发一次告警。"""
    now = now or deps.now()
    as_of = grading_day(now)
    problems = []
    with deps.connect() as conn:
        for product in products:
            primary = [m for m in deps.on_day(conn, product, as_of) if m["role"] == "primary"]
            if not primary:
                problems.append(f"{product}：{as_of} 没有主模型（ql admin set-primary）")
                continue
            version = primary[0]["model_version"]
            if runs.published(conn, product, as_of, version):
                continue
            last = runs.last_run(conn, product, as_of, version)
            why = (f"最近一次：{last['status']} {last['error_kind'] or ''} {last['error'] or ''}".rstrip()
                   if last else _upstream(conn, as_of))
            problems.append(f"{product}：{as_of} 的主模型 {version} 还没发布。{why}")
    for p in problems:
        alerts.fire("deadline", p)
    log("jobs.watchdog.done", severity="ERROR" if problems else "INFO", as_of=as_of, problems=problems)
    return problems


def _upstream(conn, as_of) -> str:
    """主模型一次都没跑过：多半是卡在前面的数据或因子那一步，把那一步最近的状态带上。"""
    for product, day, what in (("data", prev_session(as_of), "数据更新"), ("features", as_of, "因子表")):
        last = runs.last_run(conn, product, day, "-")     # 没有记录：可能是手动做的或者跳过了，看下一步
        if last is not None and last["status"] != "succeeded":
            return f"卡在{what}：{last['status']} {last['error_kind'] or ''} {last['error'] or ''}".rstrip()
    return "还没开始跑"
