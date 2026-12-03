"""QuantBook: the QC style in the research environment.

    from AlgorithmImports import *
    qb = QuantBook()                                 # by default opens the current version of Settings.data_root, everything visible
    spy = qb.add_equity("SPY").symbol
    qb.history(spy, 252, Resolution.DAILY)           # the same implementation as in the algorithm
    qb.fundamentals([spy])
    qb.set_start_date(2021, 6, 30)                   # sets "now" to just after this day's close: later history only goes up to this day
    qb.portal, qb.store                              # extension: the underlying DataPortal and Store
    qb.object_store.save("model.pkl", data)          # the strategy's object store: main.py reads the same key in a backtest

Object store (2026-12-03): run in a strategy folder (a folder with a main.py, where `ql research <name>` and Jupyter both run
strategies/<name>/research.ipynb), QuantBook opens that strategy's shared store, <data dir>/objects/<name>/: what research saves,
a backtest of the strategy reads, the way a QuantConnect project's research and algorithm share one object store.
Anywhere else it is <data dir>/objects/research/. QuantBook(project="name") picks one explicitly.

QuantBook inherits QCAlgorithm and has no engine loop. The clock defaults to just after the close of the last day of data.
In research, research.read and load_panel (read tables directly, fast) are used more often; QuantBook is there so that people who know QC can use that style directly.
"""
from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path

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
    def __init__(self, store: Store | None = None, as_of: datetime | date | None = None, project: str | None = None):
        if store is None:
            store = Store(settings_mod.load().data_root)
        if project is None:
            here = Path.cwd()
            project = here.name if (here / "main.py").is_file() else "research"
        objects_dir = store.root / "objects" / project
        ctx = _BookContext(store, ObjectStore(objects_dir, [objects_dir]))
        self._bind(ctx)
        set_resolver(ctx)                                 # in the research environment Symbol.value follows qb's clock
        if as_of is not None:
            ctx.set_time(as_of if isinstance(as_of, datetime) else datetime.combine(as_of, AFTER_CLOSE))

    @property
    def portal(self) -> DataPortal:
        return self._ctx.portal

    @property
    def store(self) -> Store:
        return self._ctx.store

    def set_start_date(self, *args) -> None:
        """Set "now" to just after this day's close."""
        self._start = to_date(args)
        self._ctx.on_set_date("start", self._start)

    def universe_history(self, universe, start, end) -> pd.Series:
        """Run the selection function once for each trading day in [start, end] (clock set to 00:00 of that day, seeing data up to the previous day's close).
        Returns a Series: row index is 00:00 of that day, value is the list of selected Symbols. Only fundamental universes are supported (the return value of add_universe or a selection function)."""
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
