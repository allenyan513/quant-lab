"""QCAlgorithm：策略的基类。属性和方法的名字、参数和 QC 的 Python 接口一致（snake_case）。

第一层（不下单的算法）全部实现；第二层实现了账户和市价单（brokerage.py，2026-11-26）。
其余第二、三层的名字登记在 unsupported.py，调到就抛 NotSupported。
引擎（或 QuantBook）通过 _bind(ctx) 把时钟、数据、object_store 等挂上来；算法拿不到 Store。
"""
from __future__ import annotations

import importlib
from datetime import date, datetime

import pandas as pd

from quantlab.contracts.errors import NotSupported

from . import brokerage as _brokerage
from . import framework as _framework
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
    raise TypeError(f"a date must be (year, month, day) or a date / datetime, got {args!r}")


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

    def on_order_event(self, order_event):
        """每笔成交、取消、无效的单回调一次（brokerage.OrderEvent）。"""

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
        self._broker = getattr(ctx, "broker", None)               # 研究环境（QuantBook）没有：不能下单
        self._security_initializer = None
        self._framework = _framework.Framework(self)
        self._benchmark = None
        self._statistics: dict[str, str] = {}

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        unsupported.check(name)
        raise AttributeError(f"{type(self).__name__} has no attribute {name!r}")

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
        """初始资金（默认 10 万美元）。set_cash(金额) 或 set_cash(币种, 金额)。"""
        self._cash = float(args[-1])
        if self._broker is not None:
            self._broker.set_cash(self._cash)

    def set_benchmark(self, symbol) -> None:
        self._benchmark = self.symbol(symbol) if isinstance(symbol, str) else symbol

    def set_time_zone(self, tz) -> None:
        name = getattr(tz, "key", tz)
        if str(name) not in (TimeZones.NEW_YORK, "US/Eastern", "EST5EDT"):
            raise NotSupported(f"set_time_zone({name}): only America/New_York is supported", 3)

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
            self.error(f"add_equity: ticker {ticker} is not found at this time, so it will have no data")
        self._manual.add(sym)
        return self._add_security(sym, resolution)

    def _add_security(self, sym: Symbol, resolution=Resolution.DAILY) -> Security:
        if sym in self.securities:
            return self.securities[sym]
        sec = Security(sym, self._ctx, resolution)
        if self._broker is not None:
            sec.holdings = self._broker.portfolio[sym]
        if self._security_initializer is not None:
            self._security_initializer(sec)
        dict.__setitem__(self.securities, sym, sec)
        return sec

    def set_security_initializer(self, initializer) -> None:
        """每只新加的证券先过一遍这个函数（QC 的写法：设手续费、滑点）。已经加了的也补上。"""
        self._security_initializer = initializer
        for sec in self.securities.values():
            initializer(sec)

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
            raise NotSupported("add_universe forms other than add_universe(selection_function) (coarse/fine, custom data, ...)", 2)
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

    # —— 账户和下单（brokerage.py）——

    def _need_broker(self) -> _brokerage.Broker:
        if self._broker is None:
            raise NotSupported("orders cannot be placed in research (QuantBook): place orders in a backtest", 2)
        return self._broker

    @property
    def portfolio(self) -> _brokerage.SecurityPortfolioManager:
        return self._need_broker().portfolio

    @property
    def transactions(self) -> _brokerage.SecurityTransactionManager:
        return self._need_broker().transactions

    def _sym(self, symbol) -> Symbol:
        return self.symbol(symbol) if isinstance(symbol, str) else getattr(symbol, "symbol", symbol)

    def market_order(self, symbol, quantity, asynchronous: bool = False, tag: str = "", order_properties=None):
        """市价单：在下一个开盘按开盘价成交（见 brokerage.py 的成交规则）。返回 OrderTicket。"""
        return self._need_broker().submit(self._sym(symbol), quantity, _brokerage.OrderType.MARKET, tag)

    def market_on_open_order(self, symbol, quantity, asynchronous: bool = False, tag: str = "", order_properties=None):
        """开盘市价单。日线引擎里市价单本来就在开盘成交，所以和 market_order 一样。"""
        return self._need_broker().submit(self._sym(symbol), quantity, _brokerage.OrderType.MARKET_ON_OPEN, tag)

    def order(self, symbol, quantity, asynchronous: bool = False, tag: str = "", order_properties=None):
        return self.market_order(symbol, quantity, asynchronous, tag)

    def calculate_order_quantity(self, symbol, target: float) -> float:
        """调到占总资产 target 的比例，还要买卖多少股（扣掉已经挂着的单）。"""
        return self._need_broker().quantity_for(self._sym(symbol), target)

    def set_holdings(self, symbol, percentage=None, liquidate_existing_holdings: bool = False, tag: str = "",
                     order_properties=None):
        """set_holdings(symbol, 比例) 或 set_holdings([PortfolioTarget(symbol, 比例), …])。
        liquidate_existing_holdings=True：不在这次目标里的持仓全部清掉。返回下了的单（OrderTicket 的列表）。"""
        broker = self._need_broker()
        if isinstance(symbol, list | tuple):
            targets = [(self._sym(t.symbol), float(t.quantity), t.tag or tag) for t in symbol]
            if percentage is not None and isinstance(percentage, bool):
                liquidate_existing_holdings = percentage
        else:
            targets = [(self._sym(symbol), float(percentage), tag)]
        tickets = []
        if liquidate_existing_holdings:
            keep = {s for s, _, _ in targets}
            for s in list(broker.portfolio.holdings()):
                if s not in keep:
                    tickets += self.liquidate(s, tag=tag or "set_holdings: liquidate what is not in the targets")
        # 先减仓后加仓：卖出的钱先算进去（成交时也是先卖后买）
        orders = [(s, self.calculate_order_quantity(s, pct), t) for s, pct, t in targets]
        for s, q, t in sorted(orders, key=lambda x: x[1] > 0):
            if q != 0:
                tickets.append(broker.submit(s, q, _brokerage.OrderType.MARKET, t))
        return tickets

    def liquidate(self, symbol=None, asynchronous: bool = False, tag: str = "Liquidated", order_properties=None):
        """清仓并取消挂着的单。不给 symbol：全部。返回下了的单。"""
        broker = self._need_broker()
        syms = [self._sym(symbol)] if symbol is not None else list(broker.portfolio.keys())
        tickets = []
        for s in syms:
            broker.transactions.cancel_open_orders(s, "canceled on liquidation")
            q = broker.portfolio[s].quantity
            if q:
                tickets.append(broker.submit(s, -q, _brokerage.OrderType.MARKET, tag))
        return tickets

    # —— 四步框架（framework.py）——

    def _uses_framework(self) -> _framework.Framework:
        self._need_broker()
        self._framework.used = True
        return self._framework

    def set_universe_selection(self, model) -> None:
        """股票池模型：FundamentalUniverseSelectionModel(选择函数)、ManualUniverseSelectionModel([代码…])，或自己写的。"""
        self.add_universe_selection(model)

    def add_universe_selection(self, model) -> None:
        self._uses_framework()
        if isinstance(model, _framework.ManualUniverseSelectionModel):
            for s in model.symbols:
                self.add_equity(s) if isinstance(s, str) else self._add_security(s)
            return
        self.add_universe(lambda fundamental: model.select(self, fundamental))

    def set_alpha(self, model) -> None:
        """看法模型（换掉已有的）。"""
        self._uses_framework().alphas = [model]

    def add_alpha(self, model) -> None:
        """再加一个看法模型：几个的看法合在一起交给组合模型。"""
        self._uses_framework().alphas.append(model)

    def set_portfolio_construction(self, model) -> None:
        self._uses_framework().pcm = model

    def set_risk_management(self, model) -> None:
        self._uses_framework().risks = [model]

    def add_risk_management(self, model) -> None:
        self._uses_framework().risks.append(model)

    def set_execution(self, model) -> None:
        self._uses_framework().execution = model

    def emit_insights(self, *insights) -> None:
        """不用 Alpha 模型、直接在算法里出看法（QC 的写法）。下一次收盘交给组合模型。"""
        items = list(insights[0]) if len(insights) == 1 and isinstance(insights[0], list | tuple) else list(insights)
        self._uses_framework().emit(items, "algorithm")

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
            raise TypeError("plot takes (chart, series, value) or (series, value)")
        self._ctx.plot(str(chart), str(series), self.time.date(), value)

    def record(self, series, value) -> None:
        self.plot(series, value)

    # —— 平台自己的扩展（QC 没有；名字不和 QC 的冲突）——

    def features(self, symbols=None, names=None, grid=None, only_universe: bool = True) -> pd.DataFrame:
        """当前时刻可见的最新一个评级日的因子表，行索引是 Symbol。
        symbols=None 取整个股票池（in_universe 的行）；给了 symbols 就只要这些（不管在不在池里）。
        grid：M 或 D；不给就取两个网格里可见日期最新的那个（同一天时每日生产用 D、回测用 M）。"""
        return self._ctx.features(symbols, names, grid, only_universe)

    def mine(self, name: str, columns=None, symbols=None) -> pd.DataFrame:
        """扩展：自己放在 data/mine/<name>.parquet 的表（quantlab/data/mine.py），只有当时已经知道的行。
        表里有 sid 列时多一列 symbol（Symbol），symbols 可以只要这几只。"""
        sids = None
        if symbols is not None:
            symbols = [symbols] if isinstance(symbols, Symbol | str) else symbols
            sids = [s.id.sid if isinstance(s, Symbol) else self._ctx.sid(s) for s in symbols]
            sids = [s for s in sids if s is not None]
        df = self._ctx.portal.mine(name, columns, sids)
        if "sid" in df.columns:
            df = df.assign(symbol=[self._ctx.symbol_of(s) for s in df["sid"]])
        return df

    def model(self, version: str):
        """quantlab.models.get(version)。"""
        return importlib.import_module("quantlab.models").get(version)

    @property
    def portal_visible_through(self) -> date:
        """扩展：当前时刻最后一个可见的交易日。"""
        return self._ctx.visible_through


__all__ = ["QCAlgorithm", "StopAlgorithm", "SecurityType"]
