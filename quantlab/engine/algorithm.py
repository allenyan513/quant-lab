"""Algorithm: the base class for strategies. Attribute and method names and parameters are snake_case.

Layer 1 (algorithms that do not trade) is fully implemented; layer 2 has the account and market orders (brokerage.py, 2026-11-26).
The remaining layer 2/3 names are registered in unsupported.py and raise NotSupported when called.
The engine (or ResearchBook) attaches the clock, data, object_store etc. through _bind(ctx); the algorithm cannot reach the Store.
"""
from __future__ import annotations

import importlib
from datetime import date, datetime, timedelta

import pandas as pd

from quantlab.core.errors import NotSupported

from . import brokerage as _brokerage
from . import framework as _framework
from . import history as _history
from . import training as _training
from . import unsupported
from .notify import Notify
from .schedule import DateRules, ScheduleManager, TimeRules
from .securities import Security, SecurityManager
from .symbol import Resolution, SecurityType, Symbol, TimeZones, check_resolution
from .universe import Universe, UniverseSettings


class StopAlgorithm(Exception):
    """Raised by self.quit(); the engine catches it and ends normally."""


def to_date(args) -> date:
    """(year, month, day) or (date / datetime) -> date."""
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


class Algorithm:
    """Base class for strategies."""

    _ctx = None

    # -- Lifecycle: overridden by subclasses --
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
        """Called once per fill, cancellation or invalid order (brokerage.OrderEvent)."""

    def on_margin_call_warning(self):
        """Called at a close when a margin account has less than 5% of its equity above the maintenance margin."""

    def on_margin_call(self, requests):
        """Called at a close when a margin account is below its maintenance margin, with the orders that will be placed
        ([SubmitOrderRequest(symbol, quantity, tag)]): return the list to place (changed, or as it is)."""
        return requests

    # -- Attached by the engine --

    def _bind(self, ctx, params: dict[str, str] | None = None) -> None:
        self._ctx = ctx
        self._params = {str(k): str(v) for k, v in (params or {}).items()}
        # training is refused only in daily production; a paper run replays like a backtest, so it may train (engine/paper.py)
        self.schedule = ScheduleManager(live_mode=bool(getattr(ctx, "live_mode", False)) and not getattr(ctx, "paper", False))
        self.date_rules = DateRules()
        self.time_rules = TimeRules()
        self.universe_settings = UniverseSettings()
        self.settings = _framework.AlgorithmSettings()                # what the framework reads
        self.securities = SecurityManager()
        self.object_store = ctx.objects
        self.models = _training.ModelStore(ctx.objects, ctx)        # models trained in this run (training.py)
        self.notify = Notify(lambda m: self.log(m))
        self._universes: list[Universe] = []
        self._manual: set[Symbol] = set()
        self._start: date | None = None
        self._end: date | None = None
        self._cash = 100_000.0
        self._broker = getattr(ctx, "broker", None)               # not available in the research environment (ResearchBook): cannot place orders
        self._security_initializer = None
        self._known: dict[Symbol, Security] = {}                     # every Security made this run, added or only traded
        self._framework = _framework.Framework(self)
        self._benchmark = None
        self._statistics: dict[str, str] = {}

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        unsupported.check(name)
        raise AttributeError(f"{type(self).__name__} has no attribute {name!r}")

    # -- Clock --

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
    def data_version(self) -> str | None:
        """Extension: the version of the data this run reads (the store's manifest), the same value run.json records.
        For keying work saved outside the run, such as models trained ahead of a backtest; it reveals no data."""
        return getattr(getattr(self._ctx, "store", None), "version", None)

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
        """True while the engine replays the days before the start that set_warm_up asked for (orders are refused then)."""
        return bool(getattr(self._ctx, "warming_up", False))

    # -- Settings --

    def set_start_date(self, *args) -> None:
        self._start = to_date(args)
        self._ctx.on_set_date("start", self._start)

    def set_end_date(self, *args) -> None:
        self._end = to_date(args)
        self._ctx.on_set_date("end", self._end)

    def set_cash(self, *args) -> None:
        """Starting cash (default 100,000 USD). set_cash(amount) or set_cash(currency, amount)."""
        self._cash = float(args[-1])
        if self._broker is not None:
            self._broker.set_cash(self._cash)

    def set_warm_up(self, period, resolution=None) -> None:
        """In initialize, as in QC: before the start, replay `period` so indicators and other state are ready on the first day.
        set_warm_up(100) or set_warm_up(100, Resolution.DAILY): the 100 trading days before the start; set_warm_up(timedelta(days=30)):
        the trading days in the 30 calendar days before it. While warming up, everything runs as usual (universe selection,
        scheduled events, on_data, on_end_of_day) except trading: orders are refused, and is_warming_up is True.
        on_warmup_finished runs once it is over (also with no warm-up)."""
        check_resolution(resolution, "set_warm_up")
        if isinstance(period, bool) or not isinstance(period, int | timedelta):
            raise TypeError(f"set_warm_up takes a number of trading days or a timedelta, got {period!r}")
        if (period if isinstance(period, int) else period.days) <= 0:
            raise ValueError(f"set_warm_up needs a period of at least one day, got {period!r}")
        setter = getattr(self._ctx, "set_warm_up", None)
        if setter is None:
            raise NotSupported("set_warm_up in the research environment", 2)
        setter(period)

    set_warmup = set_warm_up                                         # QC accepts both spellings

    def set_brokerage_model(self, brokerage, account_type=None) -> None:
        """The account (brokerage.py): set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN) to borrow
        and short. Leaving account_type out gives a cash account: borrowing is always chosen explicitly (2026-12-08)."""
        name = getattr(brokerage, "name", None) or str(brokerage)
        try:
            brokerage = _brokerage.BrokerageName(brokerage)
        except ValueError:
            raise ValueError(f"set_brokerage_model({name}): only BrokerageName.DEFAULT, QUANT_CONNECT_BROKERAGE and "
                             "INTERACTIVE_BROKERS_BROKERAGE are supported (all fill by the same rules)") from None
        account = _brokerage.AccountType.CASH if account_type is None else _brokerage.AccountType(account_type)
        if self._broker is not None:
            self._broker.set_account(brokerage, account)

    def set_benchmark(self, symbol) -> None:
        self._benchmark = self.symbol(symbol) if isinstance(symbol, str) else symbol

    def set_time_zone(self, tz) -> None:
        name = getattr(tz, "key", tz)
        if str(name) not in (TimeZones.NEW_YORK, "US/Eastern", "EST5EDT"):
            raise NotSupported(f"set_time_zone({name}): only America/New_York is supported", 3)

    def get_parameter(self, name: str, default_value=None):
        """Returns a string; None if missing and no default given. When the default is a number, convert to its type."""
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

    # -- Securities and universe --

    def add_equity(self, ticker: str, resolution=Resolution.DAILY, market=None, fill_forward=True, leverage=None,
                   extended_market_hours=False, data_normalization_mode=None, **kwargs) -> Security:
        check_resolution(resolution, "add_equity")
        sym = self._ctx.symbol(ticker)
        if sym.id.sid is None:
            self.error(f"add_equity: ticker {ticker} is not found at this time, so it will have no data")
        self._manual.add(sym)
        sec = self._add_security(sym, resolution)
        if leverage is not None:
            sec.set_leverage(leverage)
        return sec

    def _add_security(self, sym: Symbol, resolution=Resolution.DAILY) -> Security:
        if sym in self.securities:
            return self.securities[sym]
        sec = self._security_for(sym)
        sec.resolution = resolution
        dict.__setitem__(self.securities, sym, sec)
        return sec

    def _security_for(self, sym: Symbol) -> Security:
        """The one Security of `sym` for the whole run, made (and passed through the security initializer) the first time
        it is needed: when it is added, or when the broker prices an order for a stock that never was (a framework
        strategy trading stocks it picked from features). A stock that leaves the universe keeps its Security, so its
        fee and slippage models still apply when it is sold."""
        sec = self._known.get(sym)
        if sec is None:
            sec = Security(sym, self._ctx, Resolution.DAILY)
            if self._broker is not None:
                sec.holdings = self._broker.portfolio[sym]
            if self._security_initializer is not None:
                self._security_initializer(sec)
            self._known[sym] = sec
        return sec

    def set_security_initializer(self, initializer) -> None:
        """Every new security first goes through this function (set fees, slippage), including one the
        strategy trades without adding it. Already-made ones are updated too."""
        self._security_initializer = initializer
        for sec in self._known.values():
            initializer(sec)

    def remove_security(self, symbol) -> bool:
        sym = self.symbol(symbol) if isinstance(symbol, str) else symbol
        self._manual.discard(sym)
        if any(sym in u.members for u in self._universes):
            return False
        return dict.pop(self.securities, sym, None) is not None

    def add_universe(self, *args, **kwargs) -> Universe:
        """add_universe(select_function): the function receives list[Fundamental] and returns list[Symbol] or Universe.UNCHANGED."""
        fns = [a for a in args if callable(a) and not isinstance(a, type)]
        if len(args) != 1 or len(fns) != 1 or kwargs:
            raise NotSupported("add_universe forms other than add_universe(selection_function) (coarse/fine, custom data, ...)", 2)
        u = Universe(fns[0], self.universe_settings)
        self._universes.append(u)
        return u

    def fundamentals(self, symbols):
        """Get the fundamental object for a Symbol (or code) at the current time directly. Missing ones are None. One in, one out."""
        if isinstance(symbols, Symbol | str):
            return self._ctx.fundamentals_of([symbols])[0]
        return self._ctx.fundamentals_of(list(symbols))

    def symbol(self, ticker) -> Symbol:
        return self._ctx.symbol(ticker)

    # -- Account and orders (brokerage.py) --

    def _need_broker(self) -> _brokerage.Broker:
        if self._broker is None:
            raise NotSupported("orders cannot be placed in research (ResearchBook): place orders in a backtest", 2)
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
        """Market order: fills at the next open at the open price (see the fill rules in brokerage.py). Returns an OrderTicket."""
        return self._need_broker().submit(self._sym(symbol), quantity, _brokerage.OrderType.MARKET, tag)

    def market_on_open_order(self, symbol, quantity, asynchronous: bool = False, tag: str = "", order_properties=None):
        """Market-on-open order. In the daily engine market orders fill at the open anyway, so it is the same as market_order."""
        return self._need_broker().submit(self._sym(symbol), quantity, _brokerage.OrderType.MARKET_ON_OPEN, tag)

    def order(self, symbol, quantity, asynchronous: bool = False, tag: str = "", order_properties=None):
        return self.market_order(symbol, quantity, asynchronous, tag)

    def calculate_order_quantity(self, symbol, target: float) -> float:
        """How many more shares to buy or sell to reach `target` fraction of total assets (net of orders already pending)."""
        return self._need_broker().quantity_for(self._sym(symbol), target)

    def set_holdings(self, symbol, percentage=None, liquidate_existing_holdings: bool = False, tag: str = "",
                     order_properties=None):
        """set_holdings(symbol, weight) or set_holdings([PortfolioTarget(symbol, weight), ...]).
        liquidate_existing_holdings=True: close every holding not in this target. Returns the orders placed (a list of OrderTicket)."""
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
        # reduce first, then add: a cash account counts the proceeds of the sales waiting when it checks the buys (fills also sell first)
        orders = [(s, self.calculate_order_quantity(s, pct), t) for s, pct, t in targets]

        def grows(x) -> bool:
            now = broker.portfolio[x[0]].quantity + broker._waiting.get(x[0], 0.0)
            return abs(now + x[1]) > abs(now)

        for s, q, t in sorted(orders, key=grows):
            if q != 0:
                tickets.append(broker.submit(s, q, _brokerage.OrderType.MARKET, t))
        return tickets

    def liquidate(self, symbol=None, asynchronous: bool = False, tag: str = "Liquidated", order_properties=None):
        """Close out and cancel pending orders. No symbol: everything. Returns the orders placed."""
        broker = self._need_broker()
        syms = [self._sym(symbol)] if symbol is not None else list(broker.portfolio.keys())
        tickets = []
        for s in syms:
            broker.transactions.cancel_open_orders(s, "canceled on liquidation")
            q = broker.portfolio[s].quantity
            if q:
                tickets.append(broker.submit(s, -q, _brokerage.OrderType.MARKET, tag))
        return tickets

    # -- Four-step framework (framework.py) --

    def _uses_framework(self) -> _framework.Framework:
        self._need_broker()
        self._framework.used = True
        return self._framework

    def set_universe_selection(self, model) -> None:
        """Universe model: FundamentalUniverseSelectionModel(select_function), ManualUniverseSelectionModel([codes...]), or your own."""
        self.add_universe_selection(model)

    def add_universe_selection(self, model) -> None:
        self._uses_framework()
        if isinstance(model, _framework.ManualUniverseSelectionModel):
            for s in model.symbols:
                self.add_equity(s) if isinstance(s, str) else self._add_security(s)
            return
        self.add_universe(lambda fundamental: model.select(self, fundamental))

    def set_alpha(self, model) -> None:
        """Insight model (replaces the existing one)."""
        self._uses_framework().alphas = [model]

    def add_alpha(self, model) -> None:
        """Add another insight model: several models' views are combined and handed to the portfolio model."""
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
        """No Alpha model: produce insights directly in the algorithm. Handed to the portfolio model at the next close."""
        items = list(insights[0]) if len(insights) == 1 and isinstance(insights[0], list | tuple) else list(insights)
        self._uses_framework().emit(items, "algorithm")

    # -- Data --

    def history(self, *args, **kwargs) -> pd.DataFrame:
        return _history.history(self._ctx, *args, **kwargs)

    # -- Training a model (training.py; backtests only) --

    def train(self, *args):
        """train(callback) runs it now; train(date_rule, time_rule, callback) = schedule.training(...).
        Called in initialize, train(callback) runs on the first trading day at 00:00 instead: initialize runs before
        the clock is at the start date, so "now" would see data past the start."""
        if len(args) == 1:
            self.schedule.check_training()
            if not callable(args[0]):
                raise TypeError("train(callback): callback must be callable")
            defer = getattr(self._ctx, "defer_training", None)
            if defer is not None and defer(args[0]):
                return None
            return args[0]()
        return self.schedule.training(*args)

    def training_data(self, names, label: _training.Label, grid: str = "D", first=None, every: int = 1,
                      phase: int = 0) -> _training.TrainingData:
        """Extension: features (x) and labels (y) of the rows whose answer is already known now, index (date, sid).
        A row's answer needs the close label.days trading days after its rating day, so the newest label.days rating
        days are never in it: training on it cannot peek at the future. first: earliest rating day; every / phase: one
        rating day out of `every` (neighbouring days' answers overlap)."""
        return _training.build(self._ctx.portal, names, label, grid, first, every, phase,
                               cache=self._ctx.day_cache("training"))     # the phases of one retrain share the closes

    # -- Output --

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
        """plot(chart_name, series_name, value) or plot(series_name, value)."""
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

    # -- Platform extensions --

    def features(self, symbols=None, names=None, grid=None, only_universe: bool = True) -> pd.DataFrame:
        """Latest rating-day features table visible at the current time; row index is Symbol.
        symbols=None takes the whole pool (in_universe rows); with symbols given, only those (in the pool or not).
        grid: M or D; if not given, take whichever of the two grids has the newest visible date (on the same day, daily production uses D, backtest uses M)."""
        return self._ctx.features(symbols, names, grid, only_universe)

    def mine(self, name: str, columns=None, symbols=None) -> pd.DataFrame:
        """Extension: your own table at data/mine/<name>.parquet (quantlab/data/mine.py), only rows already known at that time.
        With a sid column in the table, adds a symbol column (Symbol), and symbols can limit it to those."""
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
        """quantlab.models.get(version): the file model_<version>.py in a strategy folder. A trained model with TRAINED_THROUGH: a backtest that starts on or before
        that day gets a warning (its scores up to then are in sample: the model has seen those answers)."""
        module = importlib.import_module("quantlab.models").get(version)
        note = getattr(self._ctx, "note_model", None)
        if note is not None:
            note(module)
        return module

    @property
    def portal_visible_through(self) -> date:
        """Extension: the last visible trading day at the current time."""
        return self._ctx.visible_through


__all__ = ["Algorithm", "StopAlgorithm", "SecurityType"]
