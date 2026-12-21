"""Engine: walks forward one day at a time.

There is one rule for clock advance: before each event the clock is set to the event's time, and everything the algorithm gets comes from base.at(that time).
The algorithm object cannot reach the Store, so it cannot see the future either.

Daily production (single-day run): start == end == D, D is the next trading day, and the data does not have D yet. Rule: when the last day of data is before D,
on_end_of_day is not called and there is no open or close; after-close scheduled events still run. on_data (and the four-step framework, which steps in it)
runs at D's close slot with the last bar, D-1's, when the data ends on D-1: what it emits is what a backtest emits at D-1's close, filed under D,
the day it is for (2026-12-02; before, it was skipped and set_alpha strategies emitted nothing live). With older data it is skipped. One line in the log says which.

Trading (brokerage.py, 2026-11-26): on every trading day that has a daily bar, "open" runs before the first event at 09:30 or later (corporate actions, fill pending orders),
and "close" runs after all events (mark to market at the close). On days with no daily bar (the daily production day) there is no open or close, and orders stay until the next time.

Warm-up (set_warm_up, 2026-12-20, as in QC): before the first day, the trading days it asks for run the same timetable with no
open or close and every order refused (Context.warming_up); then on_warmup_finished runs at 00:00 on the start date, with or without one.

One day is two halves, split at the open: _before_open (the events before 09:30) and _from_open (the open, the other events, the
close). A run does both for each day (step). A live session (api.LiveSession, 2026-12-20) keeps the engine and the strategy in
memory and does the same halves as the data arrives: live_begin stops after the first day's _before_open, and each live_step does
one day's _from_open and the next day's _before_open. Same code, same order, so it trades as a run of those days does.
"""
from __future__ import annotations

import inspect
import json
import traceback
from datetime import date, datetime, time, timedelta

import pandas as pd

from quantlab.core.errors import NotSupported, QuantLabError
from quantlab.data import calendar as cal
from quantlab.data.store import Store

from . import clock
from .algorithm import Algorithm, StopAlgorithm
from .brokerage import OPEN_TIME, Broker, OrderEvent
from .context import Context
from .objectstore import ObjectStore
from .paper import PaperBroker, before_open, holdings_of
from .results import Results
from .schedule import MIN_EVERY
from .slice import Slice, TradeBar
from .statistics import summarize
from .symbol import Symbol, set_resolver
from .universe import UNCHANGED, SecurityChanges


class AlgorithmError(QuantLabError):
    """A callback of the algorithm raised an exception. The original exception is in __cause__."""

    def __init__(self, kind: str, at: datetime, cause: BaseException):
        self.kind, self.at, self.cause = kind, at, cause
        super().__init__(f"{kind} ({at:%Y-%m-%d %H:%M:%S}) raised: {cause!r}")


def _overrides(algo, name: str) -> bool:
    return getattr(type(algo), name, None) is not getattr(Algorithm, name)


class Engine(Context):
    def __init__(self, algorithm: Algorithm, store: Store, start: date | None, end: date | None, live_mode: bool,
                 results: Results, objects: ObjectStore, params: dict[str, str] | None = None, *, paper: bool = False,
                 initial: dict | None = None, live_open: date | None = None, opened: bool = False):
        super().__init__(store)
        self.algo = algorithm
        self.start, self.end = start, end
        self._fixed = {"start": start, "end": end}
        self.live_mode = live_mode
        self.results = results
        self.objects = objects
        self.params = dict(params or {})
        self._kind = "initialize"
        self._said: set[str] = set()                  # logs that are said only once
        self.sessions: list[date] = []
        self.paper = paper                            # paper trading (engine/paper.py): live_mode for the algorithm, a replay for the engine
        self.initial = initial                        # the account to start from ({"cash", "positions", "orders"?, "next_order_id"?})
        self.live_open = live_open                    # a live run (api.live_run): T, the day it goes live from at the open
        self.opened = opened                          # live run: the account is already after T's open (a real broker's), so T's open is not simulated
        self.broker = PaperBroker(self) if paper else Broker(self)
        self.on_day = None                            # (done, total, day) after each trading day: progress (ql backtest writes it to the run's row)
        self._train_first: list = []                  # train(callback) called in initialize: run on the first day at 00:00
        self._frozen: dict[str, date] = {}            # model version -> TRAINED_THROUGH, for models the algorithm loaded
        self.warm_up: int | timedelta | None = None   # set_warm_up in initialize: trading days, or a span of calendar days
        self.warm_days: list[date] = []               # the days warmed up on, before the start

    # -- What the Context needs --

    def log(self, level: str, message) -> None:
        self.results.log(self.algo_time, level, message)

    def _once(self, key: str, message: str) -> None:
        if key not in self._said:
            self._said.add(key)
            self.log("LOG", message)

    def set_statistic(self, name: str, value: str) -> None:
        self.results.set_statistic(name, value)

    def note_model(self, module) -> None:
        through = getattr(module, "TRAINED_THROUGH", None)
        if through is not None:
            self._frozen[module.VERSION] = through

    def _warn_in_sample(self) -> None:
        """A frozen model trained on data through day T, backtested from a start on or before T: say so once."""
        if self.live_mode:
            return
        seen = {v: t for v, t in self._frozen.items() if self.start <= t}
        for version, through in sorted(seen.items()):
            self.log("LOG", f"Engine: model {version} was trained on answers through {through}; this backtest starts "
                            f"{self.start}, so its scores up to {through} are in sample and say nothing about the future")
        if seen:
            self.set_statistic("In-Sample Model", ", ".join(f"{v} through {t}" for v, t in sorted(seen.items())))

    def defer_training(self, callback) -> bool:
        """train(callback) during initialize waits for the first trading day (returns True); otherwise it runs now."""
        if self._kind != "initialize":
            return False
        self._train_first.append(callback)
        return True

    def set_warm_up(self, period: int | timedelta) -> None:
        if self._kind != "initialize":
            raise ValueError("set_warm_up is allowed only in initialize")
        self.warm_up = period

    def warm_up_order_refused(self) -> None:
        self._once("warm-up-order", f"{self._kind} placed or canceled an order while warming up: that is refused until the start, "
                                    f"{self.start}; check self.is_warming_up before trading, or trade in on_warmup_finished")

    def _warm_sessions(self) -> list[date]:
        """The trading days set_warm_up asked for, before the start. A live day the data does not reach yet gets the last bar
        (D-1's) at its own close, so that day is left out here: each bar reaches on_data once."""
        if self.warm_up is None or self.start is None:
            return []
        before = cal.prev_session(self.start)
        if isinstance(self.warm_up, timedelta):
            days = cal.sessions_between(self.start - self.warm_up, before)
        else:
            days = cal.sessions_between(self.start - timedelta(days=2 * self.warm_up + 10), before)[-self.warm_up:]
        last = self.data_last_day
        if (self.live_mode and not self.paper and last is not None and last == before
                and days and days[-1] == last):
            days = days[:-1]
            self.log("LOG", f"Engine: warm-up stops at {days[-1] if days else 'nothing'}: {last}'s bar reaches on_data at "
                            f"{self.start}'s close, the day it is for")
        return days

    def record_training(self, meta: dict) -> None:
        """self.models.save(...) saved a model: one row in run.json's "training" list and a line in the log."""
        self.results.training.append(meta)
        self.log("LOG", f"Model {meta['key']} trained on {meta.get('rows', '?')} rows, rating days "
                        f"{meta.get('first')} to {meta.get('last')}")

    def plot(self, chart: str, series: str, day: date, value) -> None:
        self.results.plot(chart, series, day, value)

    @property
    def portal(self):
        """initialize may read data only once the start date is known: until then the clock is at the end of the data,
        and a read would see past the start."""
        if self.start is None and self._kind == "initialize":
            raise ValueError("initialize read data before set_start_date: call set_start_date first, so the read sees "
                             "only data known before the start")
        return super().portal

    def sid(self, ticker: str) -> int | None:
        """A ticker that has no security on the start date (listed later, or the data starts later) is taken from the end
        of the data during initialize, as before 2026-12-02: only its identity, its prices still come day by day."""
        found = super().sid(ticker)
        if found is None and self._kind == "initialize" and self.start is not None:
            later = self.base.sids([str(ticker).upper()])
            if len(later):
                found = int(later.iloc[0])
                self._symbols.setdefault(found, Symbol(found, str(ticker).upper()))
                self._once(f"later-{ticker}", f"Engine: no security has the ticker {ticker} on {self.start}; using the one "
                                              "that has it at the end of the data, from its first day with a price")
        return found

    # -- What trading needs (called by brokerage.Broker) --

    def market_portal(self, day: date):
        """The DataPortal the "market" sees: at day's close (the open price, close price, and that day's splits and dividends are visible). Only for the broker simulation, not given to the algorithm."""
        return self.base.at(datetime.combine(day, cal.close_time(day)))

    def benchmark_rate(self, day: date) -> float | None:
        """The 1-month Treasury yield known at day's close (None without one): the broker's benchmark for interest on cash."""
        return self.base.treasury_yield("month1", on=day)

    def security_of(self, symbol: Symbol):
        """The Security whose fee, slippage and leverage the broker uses: the added one, or else the one made for a stock
        the strategy trades without adding it (or that left the universe), through the security initializer."""
        return dict.get(self.algo.securities, symbol) or self.algo._security_for(symbol)

    def order_event(self, ev: OrderEvent) -> None:
        if _overrides(self.algo, "on_order_event"):
            kind = self._kind
            self._kind = "on_order_event"
            try:
                self.algo.on_order_event(ev)
            finally:
                self._kind = kind

    def margin_call_warning(self) -> None:
        if _overrides(self.algo, "on_margin_call_warning"):
            kind = self._kind
            try:
                self._run_event("on_margin_call_warning", self.algo.on_margin_call_warning)
            finally:
                self._kind = kind

    def margin_call(self, requests: list) -> list:
        """The margin call's orders, as the strategy's on_margin_call returns them (unchanged if it has none)."""
        if not _overrides(self.algo, "on_margin_call"):
            return requests
        out, kind = [], self._kind
        try:
            self._run_event("on_margin_call", lambda: out.append(self.algo.on_margin_call(list(requests))))
        finally:
            self._kind = kind
        return list(out[0] or [])

    def on_set_date(self, which: str, d: date) -> None:
        fixed = self._fixed[which]
        label = "start date" if which == "start" else "end date"
        if fixed is None:
            setattr(self, which, d)
            if which == "start" and self._kind == "initialize":
                self.set_time(datetime.combine(d, time(0, 0)))   # the rest of initialize reads data as of the start, like the first day at 00:00
        elif fixed != d:
            self.log("LOG", f"Engine: ignoring the {label} {d} set in the algorithm; using {fixed} as passed in")

    # -- Main loop --

    def run(self) -> None:
        """One run from the first day to the last: a backtest, a daily production day, a paper replay."""
        old = set_resolver(self)
        try:
            self.begin()
            day = None
            try:
                self._warm()
                for done, day in enumerate(self.sessions, 1):
                    self.step(day)
                    if self.on_day is not None:
                        self.on_day(done, len(self.sessions), day)
            except StopAlgorithm:
                self.log("LOG", "Engine: the algorithm called quit(); stopping early")
            self.finish(day)
        finally:
            set_resolver(old)

    def begin(self) -> None:
        """initialize, the account to start from, the dates and the trading days: everything before the first day."""
        algo = self.algo
        algo._bind(self, self.params)
        first = self.start or self.end or self.data_last_day or date.today()  # noqa: DTZ011 -- no data and no dates: any day
        self.set_time(datetime.combine(first, time(0, 0)))
        self._run_event("initialize", algo.initialize)
        if self.initial is not None:
            held, waiting = self.initial.get("positions") or [], self.initial.get("orders") or []
            self.broker.seed(self.initial["cash"], held, waiting, self.initial.get("next_order_id"), self.initial.get("as_of"))
            where = (f"live from {self.live_open}'s open, starting from the account left" if self.live_open
                     else "paper segment starts from the previous segment's account")
            self.log("LOG", f"Engine: {where}: {len(held)} positions, {len(waiting)} open orders and "
                            f"{self.initial['cash']:,.2f} cash (the cash set_cash gave is not used)")
        if self.end is None and self.start is not None and self.data_last_day is not None:
            self.end = self.data_last_day                 # no end date given: run to the last day of data
            self.log("LOG", f"Engine: no end date; running to the last day of data, {self.end}")
        if self.start is None or self.end is None:
            raise ValueError("no start or end date: run_algorithm was not given them and the algorithm does not call set_start_date / set_end_date")
        if self._fixed["start"] is None or self._fixed["end"] is None:
            self.results.update_dates(self.start, self.end)
        if self.end < self.start:
            raise ValueError(f"end date {self.end} is before start date {self.start}")
        self.sessions = cal.sessions_between(self.start, self.end)
        self._warn_in_sample()
        if not self.sessions:
            self.log("LOG", f"Engine: no trading days between {self.start} and {self.end}")

    def step(self, day: date) -> None:
        """One trading day, whole: its events before the open, the open, the rest of its events, the close."""
        events = self._events(day)
        self._before_open(day, events)
        self._from_open(day, events)
        self._save_insights(day)

    def finish(self, day: date | None) -> None:
        """on_end_of_algorithm, at the end of the last day. day: the last day stepped (None: not one)."""
        if day is not None:
            self._save_insights(day)                       # the one issued before quit()
        last = self.sessions[-1] if self.sessions else self.end
        self.set_time(datetime.combine(last, clock.END_OF_DAY))
        self._run_event("on_end_of_algorithm", self.algo.on_end_of_algorithm)
        self._save_insights(last)

    # -- A live session (api.LiveSession): the same days, one at a time as the data arrives --

    def live_begin(self) -> None:
        """Start a strategy that stays in memory: begin, warm up, then the first day's events before its open (start == end ==
        that day). live_open None, a new account: as a backtest's first morning, what they order waits for the open.
        live_open that day, an account that goes on: they are part of the warm-up (their orders are in the account already),
        and the strategy goes live at the open. live_step goes on from there, a day at a time."""
        old = set_resolver(self)
        try:
            self.begin()
            self._warm()
            day = self.sessions[0]
            self._before_open(day, self._events(day))
            if not self.warming_up:
                self._save_insights(day)
        finally:
            set_resolver(old)

    def live_step(self, store: Store, real: dict | None = None) -> date:
        """The data reaches one more day, D: D from its open to its close, then the events of the day after before its open.
        The strategy is the one live_begin started, with everything it kept in memory. -> the day that just closed.
        real: D's open happened at a real broker (ql live): its account and executions (PaperBroker.real_open) are taken
        instead of a simulated open."""
        day = self.sessions[-1]
        self.use(store)
        if self.data_last_day is None or self.data_last_day < day:
            raise ValueError(f"a live run from {day}'s open needs data through {day}; the data ends on {self.data_last_day}")
        old = set_resolver(self)
        try:
            self._from_open(day, self._events(day), real)
            self._save_insights(day)
            ahead = cal.next_session(day)
            self.sessions.append(ahead)
            self.end = ahead
            self._before_open(ahead, self._events(ahead))
            self._save_insights(ahead)
        finally:
            set_resolver(old)
        return day

    def live_end(self) -> None:
        """on_end_of_algorithm, when a live session is closed."""
        old = set_resolver(self)
        try:
            self.finish(None)
        finally:
            set_resolver(old)

    def _warm(self) -> None:
        """set_warm_up's days, then on_warmup_finished (which runs with no warm-up too, as in QC)."""
        self.warm_days = self._warm_sessions()
        if self.warm_days:
            self.log("LOG", f"Engine: warming up on {len(self.warm_days)} trading days, {self.warm_days[0]} to "
                            f"{self.warm_days[-1]}; orders are refused until {self.start}")
            self.warming_up = True
            for day in self.warm_days:
                events = self._events(day)
                self._before_open(day, events)
                self._from_open(day, events)
        if self.live_open is not None:
            self.warming_up = True                     # and T's events before its open: they ran in the previous run (its orders wait now)
            return
        self._go_live(datetime.combine(self.start, time(0, 0)))

    def _go_live(self, at: datetime) -> None:
        self.warming_up = False
        self.algo._framework.emitted = []              # insights from the warm-up are not the run's
        self.set_time(at)
        self._run_event("on_warmup_finished", self.algo.on_warmup_finished)

    def _events(self, day: date) -> list[clock.Event]:
        """The day's timetable. train(callback) asked for in initialize runs first, at 00:00 of the first day."""
        while self._train_first:
            self.set_time(datetime.combine(day, time(0, 0)))
            call = self._train_first.pop(0)
            self._run_event(f"train: {getattr(call, '__name__', 'model')}", call)
        return self._timeline(day)

    def _before_open(self, day: date, events: list[clock.Event]) -> None:
        """A day's events before 09:30: what they order fills at this day's open."""
        for ev in events:
            if not before_open(ev.at):
                break
            self.set_time(ev.at)
            self._run_event(ev.kind, ev.call)

    def _from_open(self, day: date, events: list[clock.Event], real: dict | None = None) -> None:
        """A day from 09:30 on: the open (corporate actions, the waiting orders fill), its other events, the close.
        real: the open was a real broker's (live_step)."""
        has_data = self.data_last_day is not None and day <= self.data_last_day
        if self.paper and not has_data:
            return                                     # paper, the day the data does not reach yet: only what happens before its open
        trading = has_data and (not self.warming_up or day == self.live_open)   # warming up: the broker neither opens nor closes
        if trading:
            self._market_open(day, real)
        for ev in events:
            if before_open(ev.at):
                continue
            self.set_time(ev.at)
            self._run_event(ev.kind, ev.call)
            if trading and ev.at.time() < cal.close_time(day):
                self._intraday_orders(ev)
        if trading:
            self.set_time(datetime.combine(day, clock.END_OF_DAY))
            self.broker.market_close(day)

    def _intraday_orders(self, ev: clock.Event) -> None:
        """An order placed during market hours fills at the next trading day's open (daily data only): say so, once per event."""
        if any(o.time == ev.at for o in self.broker.pending):
            self._once(f"intraday:{ev.kind}",
                       f"{ev.kind} placed orders at {ev.at.time():%H:%M}, during market hours: with daily data they fill at the "
                       f"next trading day's open, not now. To trade at today's open, place them before 09:30")

    def _save_insights(self, day: date) -> None:
        """Record the insights newly issued this day in the run directory (insights/<date>.json)."""
        fw = self.algo._framework
        if fw.emitted:
            self.results.save_insights(day, fw.emitted)
            fw.emitted = []

    def _market_open(self, day: date, real: dict | None = None) -> None:
        if self.warming_up and day == self.live_open:
            self._go_live(datetime.combine(day, OPEN_TIME))   # a live run goes live at T's open, before the orders left fill
        self.set_time(datetime.combine(day, OPEN_TIME))
        self._kind = "fills at the open"
        if real is not None:
            self.broker.real_open(day, real)           # ql live: the broker's fills and account, nothing simulated
        elif self.opened and day == self.live_open:
            return                                     # a real broker's account: this open (fills, splits, dividends) is in it already
        else:
            self.broker.market_open(day)

    def _run_event(self, kind: str, call) -> None:
        self._kind = kind
        try:
            call()
        except (NotSupported, StopAlgorithm):
            raise
        except AlgorithmError:
            raise
        except Exception as e:
            kind = self._kind
            self.log("ERROR", f"{kind} raised: {e!r}")
            tb = traceback.format_exception(type(e), e, e.__traceback__)
            self.log("ERROR", "".join(tb[-3:]).rstrip())
            raise AlgorithmError(kind, self.algo_time, e) from e

    def _timeline(self, day: date) -> list[clock.Event]:
        algo = self.algo
        select = None
        if algo._universes and any(u.settings.schedule.fires_on(day) for u in algo._universes):
            select = lambda: self._select(day)  # noqa: E731
        last = self.data_last_day
        has_bar = last is not None and day <= last
        wants = _overrides(algo, "on_data") or algo._framework.used          # with the four-step framework: runs once at each close
        bar_day = day if has_bar else None
        if not has_bar and self.live_mode and not self.paper and wants and last is not None and last == cal.prev_session(day):
            # a live day runs the evening before D: D has no bar yet, so on_data (and the four-step framework) gets the
            # last one, D-1's. What it emits is what a backtest emits at D-1's close, filed under D (the day it is for).
            bar_day = last
            self._once("no-bar", f"Engine: data ends on {last}; no daily bar for {day} yet, so on_data runs with {last}'s "
                                 "bar and on_end_of_day is skipped")
        elif not has_bar:
            self._once("no-bar", f"Engine: data ends on {last}; no daily bars on or after {day}, so on_data and on_end_of_day are skipped")
        for ev in algo.schedule.events:
            if ev.time_rule.every is not None and ev.time_rule.every < MIN_EVERY:
                self._once(f"every-{ev.seq}", f"Engine: scheduled event {ev.name} repeats every {ev.time_rule.every}, under 30 minutes; "
                                              "the daily engine uses 30 minutes")
        on_data = (lambda: self._on_data(bar_day)) if bar_day is not None and wants else None
        eod = self._end_of_day if has_bar and _overrides(algo, "on_end_of_day") else None
        return clock.timeline(day, select=select, scheduled=algo.schedule.events, on_data=on_data, end_of_day=eod)

    # -- Universe --

    def _select(self, day: date) -> None:
        algo = self.algo
        changed = False
        for u in algo._universes:
            if not u.settings.schedule.fires_on(day):
                continue
            result = u.selector(self.section().fundamentals())
            if result is UNCHANGED:
                continue
            new = set()
            for s in result or []:
                s = self.symbol(s) if isinstance(s, str) else getattr(s, "symbol", s)
                if not isinstance(s, Symbol):
                    raise TypeError(f"the selection function must return a list of Symbols; got a {type(s).__name__} in it")
                new.add(s)
            if new != u.members:
                u.members = new
                changed = True
        if not changed:
            return
        target = set(algo._manual).union(*(u.members for u in algo._universes))
        current = set(algo.securities.keys())
        added = [algo._add_security(s, algo.universe_settings.resolution) for s in sorted(target - current)]
        removed = [dict.pop(algo.securities, s) for s in sorted(current - target)]
        changes = SecurityChanges(added, removed)
        if changes and _overrides(algo, "on_securities_changed"):
            self._kind = "on_securities_changed"
            algo.on_securities_changed(changes)
        if changes and algo._framework.used:
            self._kind = "framework: universe changed"
            algo._framework.on_securities_changed(changes)

    # -- Daily bars --

    def _on_data(self, day: date) -> None:
        algo = self.algo
        subs = {s.id.sid: s for s in algo.securities if s.id.sid is not None}
        px = self.bars_on(list(subs), day)
        if px.empty:
            return
        start = datetime.combine(day, time(0, 0))
        end = datetime.combine(day, cal.close_time(day))
        bars = {}
        for (sid, _), r in px.iterrows():
            sym = subs[int(sid)]
            bars[sym] = TradeBar(sym, start, end, float(r["open"]), float(r["high"]), float(r["low"]),
                                 float(r["close"]), float(r["volume"]))
        data = Slice(algo.time, bars)
        if _overrides(algo, "on_data"):
            algo.on_data(data)
        if algo._framework.used:
            self._kind = "framework"
            algo._framework.step(data)

    def _end_of_day(self) -> None:
        algo = self.algo
        try:
            takes_symbol = len(inspect.signature(algo.on_end_of_day).parameters) >= 1
        except (TypeError, ValueError):
            takes_symbol = True
        if takes_symbol and len(algo.securities):
            for s in sorted(algo.securities.keys()):
                algo.on_end_of_day(s)
        else:
            algo.on_end_of_day()

    # -- End --

    def trading_report(self) -> dict[str, str]:
        """A run that placed orders: write each day's account to equity.csv, fills to trades.csv and the holdings at the end to positions.json,
        compute statistics and charts (statistics.py).
        A run that placed no orders (rating-type algorithm) writes nothing and returns empty."""
        b = self.broker
        if not b.orders:
            return {}

        run_dir = self.results.run_dir
        shorted = any(d.short for d in b.days)       # long and short columns only for a run that held a short: a long-only run's files stay as they were
        sides = ("long", "short", "long_pnl", "short_pnl", "interest_pnl") if shorted else ()
        eq = pd.DataFrame([vars(d) for d in b.days], columns=["day", "cash", "holdings", "equity", *sides])
        bench = self._benchmark_prices([d.day for d in b.days])
        if bench is not None:
            eq["benchmark"] = eq["day"].map(lambda d: bench.get(pd.Timestamp(d)))
        eq.to_csv(run_dir / "equity.csv", index=False)
        pd.DataFrame([vars(f) for f in b.fills],
                     columns=["day", "order_id", "symbol", "sid", "quantity", "price", "fee", "tag"]
                     ).to_csv(run_dir / "trades.csv", index=False)
        if eq.empty:
            return {"Fills": str(len(b.fills))}
        _write_positions(run_dir / "positions.json", b)
        stats, charts = summarize(eq.set_index("day")["equity"], b.start_cash,
                                  None if bench is None else bench.set_axis([t.date() for t in bench.index]),
                                  traded=b.traded, fees=sum(f.fee for f in b.fills), dividends=b.dividends,
                                  fills=sum(1 for f in b.fills if f.order_id), cash=eq.set_index("day")["cash"],
                                  sides=eq.set_index("day")[["long", "short"]] if shorted else None,
                                  risk_free=self._risk_free([d.day for d in b.days]))
        if shorted:                                   # each side's profit; with the interest they add up to the net profit
            stats["Long P&L"] = f"${b.side_pnl['long']:,.0f}"
            stats["Short P&L"] = f"${b.side_pnl['short']:,.0f}"
            stats["Interest P&L"] = f"${b.interest_earned - b.interest:,.0f}"
        if b.interest:
            stats["Margin Interest"] = f"${b.interest:,.0f}"
        if b.interest_earned:
            stats["Interest Earned"] = f"${b.interest_earned:,.0f}"
        if b.borrow_fees:
            stats["Borrow Fees"] = f"${b.borrow_fees:,.0f}"
        if b.margin_calls:
            stats["Margin Calls"] = str(b.margin_calls)
        for chart, series in charts.items():
            self.results.charts.setdefault(chart, {}).update(series)
        return stats

    def _risk_free(self, days: list[date]):
        """The risk-free rate for each day's return, a year: the 1-month Treasury yield known at the close before it (0 when none is
        known): the rate beta and alpha are counted over (statistics.py)."""
        if not days:
            return None
        before = [self.base.session_offset(days[0], -1), *days[:-1]]
        return pd.Series([self.benchmark_rate(d) or 0.0 for d in before], index=days)

    def _benchmark_prices(self, days: list[date]):
        """The benchmark's (set by set_benchmark, default SPY) total-return prices: from the trading day before the first day to the last day."""
        if not days:
            return None
        bench = self.algo.benchmark or self.symbol("SPY")
        sid = getattr(getattr(bench, "id", None), "sid", None)
        if sid is None:
            return None
        portal = self.market_portal(days[-1])
        first = portal.session_offset(days[0], -1)
        px = portal.prices([sid], ("close",), first=first, last=days[-1], adjust="total")
        if px.empty:
            return None
        return px["close"].droplevel("sid")


def _write_positions(path, b: Broker) -> None:
    """The holdings at the last day's close, as a paper day file has them (2026-12-02): {"day", "cash", "equity", "positions":
    [{"symbol", "sid", "quantity", "avg_price", "price", "value", "weight", "since"}]}. since: the day of the fill that opened the
    holding this time (held without a break since)."""
    since, qty = {}, {}
    for f in b.fills:
        before = qty.get(f.sid, 0.0)
        qty[f.sid] = before + f.quantity
        if abs(before) < 1e-9 <= abs(qty[f.sid]):
            since[f.sid] = str(f.day)
    last = b.days[-1]
    rows = []
    for p in holdings_of(b):
        value = p["quantity"] * p["price"] if p["price"] is not None else None
        rows.append({**p, "value": value, "weight": value / last.equity if value is not None and last.equity else None,
                     "since": since.get(p["sid"])})
    path.write_text(json.dumps({"day": str(last.day), "cash": last.cash, "equity": last.equity, "positions": rows}), encoding="utf-8")
