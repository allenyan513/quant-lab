"""每日流水线什么时候跑、数据卡住以后哪几天要手动补跑。后台"数据卡住了"的卡片和 ql data blocked 用。

定时在 GitHub Actions（.github/workflows/daily.yml），这里抄了一份 cron（测试会和那个文件对一遍）：
美东工作日 17:00 起每 30 分钟一次，冬令时到 22:30、夏令时到 23:30。每次评 grading_day(那一刻)，也就是下一个交易日。

卡住以后：
- 放行了（判完、FMP 到齐）下一次定时就重试数据更新，评那时的下一个交易日。
- 在它之前没发布的评级日，定时不会补，要手动补跑（Actions → daily → Run workflow，填评级日）。
  按从晚到早的顺序：最晚那天先跑，数据一次更新到它要的那天；前面几天的数据那一步就跳过了，不会重复取 FMP。
  不想等定时，也可以现在就从最晚那天开始手动跑。
"""
from datetime import UTC, date, datetime, timedelta

from quantlab.core import NY, runs
from quantlab.data.calendar import grading_day, next_session, sessions_between
from quantlab.sweetvaluelab import store as grade_store
from quantlab.sweetvaluelab.watchdog import PRODUCTS_WITH_PRIMARY

DAILY_CRONS = ("0,30 22,23 * * 1-5", "0,30 0-3 * * 2-6")     # UTC，和 .github/workflows/daily.yml 一致
ACTIONS_URL = "https://github.com/allenyan513/quant-lab/actions/workflows/daily.yml"
LOOKBACK_DAYS = 30                                             # 没发布的评级日最多往回找这么多天


def next_daily_run(now: datetime) -> datetime:
    """now 以后（含 now 这一分钟）下一次定时调 /tasks/daily 的时刻，美东时间。GitHub 的定时常常晚几分钟到半小时。"""
    t = now.astimezone(UTC).replace(second=0, microsecond=0)
    if t < now:
        t += timedelta(minutes=1)
    for _ in range(8 * 24 * 60):                               # 最多找 8 天
        if any(_matches(c, t) for c in DAILY_CRONS):
            return t.astimezone(NY)
        t += timedelta(minutes=1)
    raise ValueError("no scheduled run within 8 days: is DAILY_CRONS wrong?")


def _matches(cron: str, t: datetime) -> bool:
    """只认 daily.yml 里用到的写法：*、a,b、a-b。星期 0 = 周日。"""
    minute, hour, dom, month, dow = cron.split()
    return all(_field(spec, v) for spec, v in ((minute, t.minute), (hour, t.hour), (dom, t.day), (month, t.month),
                                               (dow, (t.weekday() + 1) % 7)))


def _field(spec: str, v: int) -> bool:
    for part in spec.split(","):
        if part == "*":
            return True
        lo, _, hi = part.partition("-")
        if int(lo) <= v <= int(hi or lo):
            return True
    return False


def unpublished(conn, now: datetime, products=PRODUCTS_WITH_PRIMARY) -> list[date]:
    """到 grading_day(now) 为止，要求按时发布的策略里，有当前版本却还没发布的评级日（从晚到早）。
    从最近一次发布的下一个交易日开始找，最多往回 LOOKBACK_DAYS 天。"""
    last = grading_day(now)
    out: set[date] = set()
    for product in products:
        done = runs.latest_published(conn, product, "primary")
        first = next_session(done["as_of"]) if done else last - timedelta(days=LOOKBACK_DAYS)
        first = max(first, last - timedelta(days=LOOKBACK_DAYS))
        for d in sessions_between(first, last) if first <= last else []:
            primary = grade_store.primary_on(conn, product, d)
            if primary and not runs.published(conn, product, d, primary["model_version"]):
                out.add(d)
    return sorted(out, reverse=True)


def release_plan(conn, now: datetime) -> dict:
    """卡住以后的安排：next_run（下一次定时，美东）、next_as_of（它评哪一天）、
    missed（没发布的评级日，从晚到早）、manual（其中定时不会补、要手动补跑的，从晚到早，也就是补跑的顺序）、actions_url。"""
    run = next_daily_run(now)
    nxt = grading_day(run)
    missed = unpublished(conn, now)
    return {"next_run": run, "next_as_of": nxt, "missed": missed, "manual": [d for d in missed if d < nxt],
            "actions_url": ACTIONS_URL}


def describe_release(plan: dict, pending: int = 0, needs_code: bool = False) -> str:
    """给命令行打印的一段话。pending：还没判的条数；needs_code：有要改代码才能放行的检查。"""
    run = f"{plan['next_run']:%m-%d %H:%M} (New York)"
    if needs_code:
        lines = ["When it takes effect: one check needs a code fix; once it is merged into main, the next scheduled run lets it through."]
    elif pending:
        lines = [f"When it takes effect: {pending} item(s) still need a verdict; after that the next scheduled run (about {run}) lets it through and grades {plan['next_as_of']}."]
    else:
        lines = [f"When it takes effect: the next scheduled run retries at about {run} and then grades {plan['next_as_of']} (GitHub schedules often run minutes to half an hour late)."]
    if plan["manual"]:
        order = " -> ".join(str(d) for d in plan["manual"])
        lines.append(f"The schedule will not backfill these grading days; once released, rerun them by hand (Actions -> daily -> Run workflow, one grading day at a time, "
                     f"in this order): {order}. The latest day runs first and fetches all the data; the earlier days skip the data step. {plan['actions_url']}")
    return "\n".join(lines)
