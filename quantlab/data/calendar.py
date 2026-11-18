"""交易日历（契约 K5）：纽交所哪天开市，含未来的日期。

来自 exchange_calendars 的 XNYS 日历，不读数据仓库。数据仓库里另有一张 calendar 表（已经发生的交易日，
由 M1 从实际有价格的日子生成），两者在重叠的日期上应该一致，M1 有一项检查盯着。
"""
from datetime import date, datetime, time
from functools import cache

import exchange_calendars as xcals
import pandas as pd

from quantlab.core import NY

CLOSE = time(16, 0)
HALF_DAY_CLOSE = time(13, 0)


@cache
def _cal():
    return xcals.get_calendar("XNYS", start="1960-01-01")      # 老公司的上市日期和早年财报的可知日期要用到


def is_session(d: date) -> bool:
    """这一天纽交所开不开市。"""
    return bool(_cal().is_session(pd.Timestamp(d)))


def next_session(d: date) -> date:
    """d 之后的第一个交易日（不含 d）。"""
    return _cal().date_to_session(pd.Timestamp(d) + pd.Timedelta(days=1), direction="next").date()


def prev_session(d: date) -> date:
    """d 之前的最后一个交易日（不含 d）。"""
    return _cal().date_to_session(pd.Timestamp(d) - pd.Timedelta(days=1), direction="previous").date()


def sessions_between(first: date, last: date) -> list[date]:
    """first 到 last（两头都含）之间的交易日，升序。"""
    if last < first:
        return []
    return [t.date() for t in _cal().sessions_in_range(pd.Timestamp(first), pd.Timestamp(last))]


def is_half_day(d: date) -> bool:
    """这一天是不是提前收盘（13:00）。"""
    return pd.Timestamp(d) in _half_days()


@cache
def _half_days() -> frozenset:
    return frozenset(pd.DatetimeIndex(_cal().early_closes).tz_localize(None).normalize())


def close_time(d: date) -> time:
    return HALF_DAY_CLOSE if is_half_day(d) else CLOSE


def grading_day(now: datetime | None = None) -> date:
    """每日任务该给哪一天评级。

    今天是交易日而且还没收盘：今天（用到昨天收盘为止的数据）。
    其余情况（收盘后、周末、假日）：下一个交易日。
    now 默认是现在；不带时区的按美东时间算。"""
    now = now or datetime.now(NY)
    now = now.astimezone(NY) if now.tzinfo else now.replace(tzinfo=NY)
    d = now.date()
    if is_session(d) and now.time() < close_time(d):
        return d
    return next_session(d)
