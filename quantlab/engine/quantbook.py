"""QuantBook：研究环境里的 QC 写法（M3 文档第 11 节）。

    from AlgorithmImports import *
    qb = QuantBook()                                 # 默认打开 Settings.data_root 的当前版本，全部可见
    spy = qb.add_equity("SPY").symbol
    qb.history(spy, 252, Resolution.DAILY)           # 和算法里同一个实现
    qb.fundamentals([spy])
    qb.set_start_date(2021, 6, 30)                   # 把"现在"拨到这一天收盘之后：之后的 history 只到这一天
    qb.portal, qb.store                              # 扩展：底下的 DataPortal 和 Store

QuantBook 继承 QCAlgorithm，没有引擎循环。时钟默认在数据最后一天收盘之后。
研究里更常用的是 M2 的 read 和 load_panel（直接读表，快）；QuantBook 的意义是让熟悉 QC 的写法能直接用。
"""
from __future__ import annotations

from datetime import date, datetime, time

import pandas as pd

from quantlab.core import settings as settings_mod
from quantlab.data import calendar as cal
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

from .algorithm import QCAlgorithm, to_date
from .context import Context
from .objectstore import ObjectStore
from .symbol import set_resolver
from .universe import UNCHANGED, Universe

AFTER_CLOSE = time(23, 59)


class _BookContext(Context):
    live_mode = False

    def __init__(self, store: Store, objects: ObjectStore):
        super().__init__(store)
        self.objects = objects
        self.start = self.end = None
        self.statistics: dict[str, str] = {}
        self.charts: dict[str, dict[str, list]] = {}

    def on_set_date(self, which: str, d: date) -> None:
        if which == "start":
            self.set_time(datetime.combine(d, AFTER_CLOSE))

    def set_statistic(self, name: str, value: str) -> None:
        self.statistics[name] = value

    def plot(self, chart: str, series: str, day: date, value) -> None:
        self.charts.setdefault(chart, {}).setdefault(series, []).append([day.isoformat(), float(value)])


class QuantBook(QCAlgorithm):
    def __init__(self, store: Store | None = None, as_of: datetime | date | None = None):
        if store is None:
            store = Store(settings_mod.load().data_root)
        objects_dir = store.root / "objects" / "research"
        ctx = _BookContext(store, ObjectStore(objects_dir, [objects_dir]))
        self._bind(ctx)
        set_resolver(ctx)                                 # 研究环境里 Symbol.value 跟着 qb 的时钟
        if as_of is not None:
            ctx.set_time(as_of if isinstance(as_of, datetime) else datetime.combine(as_of, AFTER_CLOSE))

    @property
    def portal(self) -> DataPortal:
        return self._ctx.portal

    @property
    def store(self) -> Store:
        return self._ctx.store

    def set_start_date(self, *args) -> None:
        """把"现在"拨到这一天收盘之后。"""
        self._start = to_date(args)
        self._ctx.on_set_date("start", self._start)

    def universe_history(self, universe, start, end) -> pd.Series:
        """对 [start, end] 的每个交易日跑一次选择函数（时钟拨到那天的 00:00，看得到前一天收盘为止的数据）。
        返回 Series：行索引是那天 00:00，值是选中的 Symbol 列表。只支持基本面股票池（add_universe 的返回值或选择函数）。"""
        fn = universe.selector if isinstance(universe, Universe) else universe
        start, end = to_date([start]), to_date([end])
        ctx = self._ctx
        saved = ctx.now
        out = {}
        try:
            for d in cal.sessions_between(start, end):
                if ctx.data_last_day is not None and d > cal.next_session(ctx.data_last_day):
                    break
                at = datetime.combine(d, time(0, 0))
                ctx.set_time(at)
                chosen = fn(ctx.section().fundamentals())
                if chosen is UNCHANGED:
                    chosen = out[max(out)] if out else []
                out[pd.Timestamp(at)] = list(chosen)
        finally:
            ctx.set_time(saved)
        return pd.Series(out, dtype=object, name="symbols")
