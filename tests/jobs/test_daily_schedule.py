"""每日流水线的定时：抄的 cron 和 daily.yml 一致；下一次定时的时刻；卡住以后的安排怎么说。"""
import re
from datetime import date, datetime

from quantlab.core import NY
from quantlab.core.settings import REPO
from quantlab.jobs.schedule import DAILY_CRONS, describe_release, next_daily_run

WATCHDOG = "30 2 * * 2-6"


def test_crons_match_the_workflow():
    text = (REPO / ".github" / "workflows" / "daily.yml").read_text()
    crons = [c for c in re.findall(r'cron:\s*"([^"]+)"', text) if c != WATCHDOG]
    assert tuple(crons) == DAILY_CRONS


def at(*args) -> datetime:
    return datetime(*args, tzinfo=NY)


def test_next_daily_run():
    # 冬令时（美东 = UTC−5）：工作日 17:00–22:30 每 30 分钟
    assert next_daily_run(at(2026, 11, 25, 9, 0)) == at(2026, 11, 25, 17, 0)        # 周三上午 → 当天 17:00
    assert next_daily_run(at(2026, 11, 25, 17, 0)) == at(2026, 11, 25, 17, 0)       # 正好赶上
    assert next_daily_run(at(2026, 11, 25, 17, 10)) == at(2026, 11, 25, 17, 30)
    assert next_daily_run(at(2026, 11, 25, 22, 40)) == at(2026, 11, 26, 17, 0)      # 过了当天最后一次
    assert next_daily_run(at(2026, 11, 27, 22, 30)) == at(2026, 11, 27, 22, 30)     # 周五晚上（UTC 是周六）
    assert next_daily_run(at(2026, 11, 28, 10, 0)) == at(2026, 11, 30, 17, 0)       # 周六 → 周一
    # 夏令时（美东 = UTC−4）：18:00 起
    assert next_daily_run(at(2026, 7, 8, 12, 0)) == at(2026, 7, 8, 18, 0)


def test_describe_release():
    plan = {"next_run": at(2026, 11, 25, 17, 0), "next_as_of": date(2026, 11, 26), "missed": [date(2026, 11, 25), date(2026, 11, 24)],
            "manual": [date(2026, 11, 25), date(2026, 11, 24)], "actions_url": "https://example/actions"}
    text = describe_release(plan)
    assert "11-25 17:00" in text and "2026-11-26" in text and "2026-11-25 -> 2026-11-24" in text
    assert "2 item(s) still need a verdict" in describe_release(plan, pending=2)
    assert "needs a code fix" in describe_release({**plan, "manual": []}, needs_code=True)
    assert "rerun them by hand" not in describe_release({**plan, "manual": []})
