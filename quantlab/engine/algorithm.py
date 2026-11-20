"""QCAlgorithm：策略的基类（M3 文档第 4 节）。属性和方法的名字、参数和 QC 的 Python 接口一致（snake_case）。

只实现第一层（不下单的算法）。第二、三层的名字登记在 unsupported.py，调到就抛 NotSupported。
引擎（或 QuantBook）通过 _bind(ctx) 把时钟、数据、object_store 等挂上来；算法拿不到 Store。
"""
from __future__ import annotations

import importlib
from datetime import date, datetime

import pandas as pd

from quantlab.contracts.errors import NotSupported

from . import history as _history
from . import unsupported
from .notify import Notify
from .schedule import DateRules, ScheduleManager, TimeRules
from .securities import Security, SecurityManager
from .symbol import Resolution, SecurityType, Symbol, TimeZones, check_resolution
from .universe import Universe, UniverseSettings


class StopAlgorithm(Exception):
    """self.quit() 抛出，引擎接住后正常结束。"""


def to_date(args) -> date:
    """(年, 月, 日) 或 (date / datetime) → date。"""
    if len(args) == 3:
        return date(int(args[0]), int(args[1]), int(args[2]))
    if len(args) == 1:
        a = args[0]
        if isinstance(a, datetime):
            return a.date()
        if isinstance(a, date):
            return a
        if isinstance(a, str):
            return date.fromisoformat(a)
    raise TypeError(f"日期要写成 (年, 月, 日) 或一个 date / datetime，收到 {args!r}")


class QCAlgorithm:
    """策略的基类。"""

    _ctx = None

    # —— 生命周期：子类覆盖 ——
    def initialize(self):
        pass

    def on_data(self, slice):
        pass

    def on_securities_changed(self, changes):
        pass

    def on_end_of_day(self, symbol=None):
        pass

    def on_end_of_algorithm(self):
        pass

    def on_warmup_finished(self):
        pass

    # —— 引擎挂上来 ——

    def _bind(self, ctx, params: dict[str, str] | None = None) -> None:
        self._ctx = ctx
        self._params = {str(k): str(v) for k, v in (params or {}).items()}
        self.schedule = ScheduleManager()
        self.date_rules = DateRules()
        self.time_rules = TimeRules()
        self.universe_settings = UniverseSettings()
        self.securities = SecurityManager()
        self.object_store = ctx.objects
        self.notify = Notify(lambda m: self.log(m))
        self._universes: list[Universe] = []
        self._manual: set[Symbol] = set()
        self._start: date | None = None
        self._end: date | None = None
        self._cash = 100_000.0
        self._benchmark = None
        self._statistics: dict[str, str] = {}

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        unsupported.check(name)
        raise AttributeError(f"{type(self).__name__} 没有属性 {name!r}")

    # —— 时钟 ——

    @property
    def time(self) -> datetime:
        return self._ctx.algo_time

    @property
    def utc_time(self) -> datetime:
        return self._ctx.utc_time

    @property
    def live_mode(self) -> bool:
        return bool(self._ctx.live_mode)

    @property
    def start_date(self) -> datetime | None:
        d = self._ctx.start or self._start
        return datetime.combine(d, datetime.min.time()) if d else None

    @property
    def end_date(self) -> datetime | None:
        d = self._ctx.end or self._end
        return datetime.combine(d, datetime.min.time()) if d else None

    @property
    def benchmark(self):
        return self._benchmark

    @property
    def is_warming_up(self) -> bool:
        return False

    # —— 设置 ——

    def set_start_date(self, *args) -> None:
        self._start = to_date(args)
        self._ctx.on_set_date("start", self._start)

    def set_end_date(self, *args) -> None:
        self._end = to_date(args)
        self._ctx.on_set_date("end", self._end)

    def set_cash(self, *args) -> None:
        """记下来；第一层用不到。set_cash(金额) 或 set_cash(币种, 金额)。"""
        self._cash = float(args[-1])

    def set_benchmark(self, symbol) -> None:
        self._benchmark = self.symbol(symbol) if isinstance(symbol, str) else symbol

    def set_time_zone(self, tz) -> None:
        name = getattr(tz, "key", tz)
        if str(name) not in (TimeZones.NEW_YORK, "US/Eastern", "EST5EDT"):
            raise NotSupported(f"set_time_zone({name})：只支持 America/New_York", 3)

    def get_parameter(self, name: str, default_value=None):
        """返回字符串；没有且没给默认值返回 None。默认值是数时按它的类型转（QC 的写法）。"""
        v = self._params.get(name)
        if v is None:
            return default_value
        if isinstance(default_value, bool):
            return v.strip().lower() in ("1", "true", "yes")
        if isinstance(default_value, int):
            return int(v)
        if isinstance(default_value, float):
            return float(v)
        return v

    @property
    def parameters(self) -> dict[str, str]:
        return dict(self._params)

    # —— 证券和股票池 ——

    def add_equity(self, ticker: str, resolution=Resolution.DAILY, market=None, fill_forward=True, leverage=None,
                   extended_market_hours=False, data_normalization_mode=None, **kwargs) -> Security:
        check_resolution(resolution, "add_equity")
        sym = self._ctx.symbol(ticker)
        if sym.id.sid is None:
            self.error(f"add_equity：当时找不到代码 {ticker}，它不会有数据")
        self._manual.add(sym)
        return self._add_security(sym, resolution)

    def _add_security(self, sym: Symbol, resolution=Resolution.DAILY) -> Security:
        if sym in self.securities:
            return self.securities[sym]
        sec = Security(sym, self._ctx, resolution)
        dict.__setitem__(self.securities, sym, sec)
        return sec

    def remove_security(self, symbol) -> bool:
        sym = self.symbol(symbol) if isinstance(symbol, str) else symbol
        self._manual.discard(sym)
        if any(sym in u.members for u in self._universes):
            return False
        return dict.pop(self.securities, sym, None) is not None

    def add_universe(self, *args, **kwargs) -> Universe:
        """add_universe(选择函数)：函数收到 list[Fundamental]，返回 list[Symbol] 或 Universe.UNCHANGED。"""
        fns = [a for a in args if callable(a) and not isinstance(a, type)]
        if len(args) != 1 or len(fns) != 1 or kwargs:
            raise NotSupported("add_universe 除了 add_universe(选择函数) 以外的写法（coarse/fine、自定义数据等）", 2)
        u = Universe(fns[0], self.universe_settings)
        self._universes.append(u)
        return u

    def fundamentals(self, symbols):
        """按 Symbol（或代码）直接取当前时刻的基本面对象。找不到的位置是 None。给一只就返回一个。"""
        if isinstance(symbols, Symbol | str):
            return self._ctx.fundamentals_of([symbols])[0]
        return self._ctx.fundamentals_of(list(symbols))

    def symbol(self, ticker) -> Symbol:
        return self._ctx.symbol(ticker)

    # —— 数据 ——

    def history(self, *args, **kwargs) -> pd.DataFrame:
        return _history.history(self._ctx, *args, **kwargs)

    # —— 输出 ——

    def log(self, message) -> None:
        self._ctx.log("LOG", message)

    def debug(self, message) -> None:
        self._ctx.log("DEBUG", message)

    def error(self, message) -> None:
        self._ctx.log("ERROR", message)

    def quit(self, message: str = "") -> None:
        if message:
            self.log(message)
        raise StopAlgorithm(message)

    def set_runtime_statistic(self, name, value) -> None:
        self._statistics[str(name)] = str(value)
        self._ctx.set_statistic(str(name), str(value))

    def set_summary_statistic(self, name, value) -> None:
        self.set_runtime_statistic(name, value)

    def plot(self, *args) -> None:
        """plot(图名, 序列名, 数值) 或 plot(序列名, 数值)。"""
        if len(args) == 3:
            chart, series, value = args
        elif len(args) == 2:
            chart = series = args[0]
            value = args[1]
        else:
            raise TypeError("plot 的参数是 (图名, 序列名, 数值) 或 (序列名, 数值)")
        self._ctx.plot(str(chart), str(series), self.time.date(), value)

    def record(self, series, value) -> None:
        self.plot(series, value)

    # —— 平台自己的扩展（QC 没有；名字不和 QC 的冲突）——

    def features(self, symbols=None, names=None, grid=None, only_universe: bool = True) -> pd.DataFrame:
        """当前时刻可见的最新一个评级日的因子表（契约 K2 的 features），行索引是 Symbol。
        symbols=None 取整个股票池（in_universe 的行）；给了 symbols 就只要这些（不管在不在池里）。
        grid：M 或 D；不给就取两个网格里可见日期最新的那个（同一天时每日生产用 D、回测用 M）。"""
        return self._ctx.features(symbols, names, grid, only_universe)

    def model(self, version: str):
        """quantlab.models.get(version)（契约 K7）。"""
        return importlib.import_module("quantlab.models").get(version)

    @property
    def portal_visible_through(self) -> date:
        """扩展：当前时刻最后一个可见的交易日。"""
        return self._ctx.visible_through


__all__ = ["QCAlgorithm", "StopAlgorithm", "SecurityType"]
