"""一天之内的时刻表。每个交易日 D，按美东时间依次：

| 序 | 时刻 | 事件 | 数据可见到 |
|---|---|---|---|
| 1 | 00:00 | 股票池选择（今天该选时） | D−1 收盘 |
| 2 | 00:00 | on_securities_changed（有变化时，紧跟在选择后面） | D−1 收盘 |
| 3 | 开盘前的定时事件，按时刻 | 登记的函数 | D−1 收盘 |
| 4 | 09:30–16:00 之间的定时事件 | 登记的函数 | D−1 收盘 |
| 5 | 收盘（16:00，半日市 13:00） | on_data(slice)，带 D 的日线 | D 收盘 |
| 6 | 收盘后的定时事件（含恰好在收盘时刻的） | 登记的函数 | D 收盘 |
| 7 | 23:59 | on_end_of_day | D 收盘 |

同一时刻的先后：选股 < on_data < 定时事件（按登记顺序）< on_end_of_day。
数据可见到哪一天不靠这张表本身，而是靠 DataPortal：每个事件前时钟拨到它的时刻，portal 自己按时刻判断。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time

from quantlab.data import calendar as cal

END_OF_DAY = time(23, 59)
SELECT, ON_DATA, SCHEDULED, END = 0, 1, 2, 3


@dataclass(frozen=True)
class Event:
    at: datetime                 # 不带时区，美东
    order: int                   # 同一时刻的先后
    seq: int
    kind: str                    # 日志和报错里用的名字
    call: Callable[[], None]

    def key(self) -> tuple:
        return (self.at, self.order, self.seq)


def timeline(day: date, *, select: Callable | None, scheduled: list, on_data: Callable | None,
             end_of_day: Callable | None) -> list[Event]:
    """一天的事件，排好序。scheduled 是 ScheduledEvent 的列表；select / on_data / end_of_day 为 None 就不排。"""
    out: list[Event] = []
    if select is not None:
        out.append(Event(datetime.combine(day, time(0, 0)), SELECT, 0, "universe selection", select))
    for ev in scheduled:
        for t in ev.times_on(day):
            out.append(Event(datetime.combine(day, t), SCHEDULED, ev.seq, f"scheduled event {ev.name}", ev.callback))
    if on_data is not None:
        out.append(Event(datetime.combine(day, cal.close_time(day)), ON_DATA, 0, "on_data", on_data))
    if end_of_day is not None:
        out.append(Event(datetime.combine(day, END_OF_DAY), END, 0, "on_end_of_day", end_of_day))
    return sorted(out, key=Event.key)
