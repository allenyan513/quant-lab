"""Engine：一天一天往前走。

时钟推进的规则只有一条：每个事件之前把时钟拨到事件的时刻，算法拿到的一切都来自 base.at(这个时刻)。
算法对象拿不到 Store，所以想看未来也看不到。

每日生产（单日运行）：start == end == D，D 是下一个交易日，数据里还没有 D。规则：数据的最后一天早于 D 时
跳过第 5–7 步（on_data、收盘后的定时事件照常排，但 on_data 和 on_end_of_day 不调），并在日志里写一行说明。
评级算法的工作都在第 1–3 步，不受影响。

交易（brokerage.py，2026-11-26）：每个有日线的交易日，在第一个 09:30 及以后的事件之前"开盘"（公司行为、成交挂着的单），
全部事件之后"收盘"（按收盘价记净值）。没有日线的日子（每日生产的那一天）不开盘也不收盘，单子留到下一次。
"""
from __future__ import annotations

import inspect
import traceback
from datetime import date, datetime, time

from quantlab.contracts.errors import NotSupported, QuantLabError
from quantlab.data import calendar as cal
from quantlab.data.store import Store

from . import clock
from .algorithm import QCAlgorithm, StopAlgorithm
from .brokerage import OPEN_TIME, Broker, OrderEvent
from .context import Context
from .objectstore import ObjectStore
from .results import Results
from .schedule import MIN_EVERY
from .slice import Slice, TradeBar
from .symbol import Symbol, set_resolver
from .universe import UNCHANGED, SecurityChanges


class AlgorithmError(QuantLabError):
    """算法的某个回调抛了异常。原来的异常在 __cause__ 里。"""

    def __init__(self, kind: str, at: datetime, cause: BaseException):
        self.kind, self.at, self.cause = kind, at, cause
        super().__init__(f"{kind}（{at:%Y-%m-%d %H:%M:%S}）抛出异常：{cause!r}")


def _overrides(algo, name: str) -> bool:
    return getattr(type(algo), name, None) is not getattr(QCAlgorithm, name)


class Engine(Context):
    def __init__(self, algorithm: QCAlgorithm, store: Store, start: date | None, end: date | None, live_mode: bool,
                 results: Results, objects: ObjectStore, params: dict[str, str] | None = None):
        super().__init__(store)
        self.algo = algorithm
        self.start, self.end = start, end
        self._fixed = {"start": start, "end": end}
        self.live_mode = live_mode
        self.results = results
        self.objects = objects
        self.params = dict(params or {})
        self._kind = "initialize"
        self._said: set[str] = set()                  # 只说一次的日志
        self.sessions: list[date] = []
        self.broker = Broker(self)

    # —— Context 要的 ——

    def log(self, level: str, message) -> None:
        self.results.log(self.algo_time, level, message)

    def _once(self, key: str, message: str) -> None:
        if key not in self._said:
            self._said.add(key)
            self.log("LOG", message)

    def set_statistic(self, name: str, value: str) -> None:
        self.results.set_statistic(name, value)

    def plot(self, chart: str, series: str, day: date, value) -> None:
        self.results.plot(chart, series, day, value)

    # —— 交易要的（brokerage.Broker 调）——

    def market_portal(self, day: date):
        """"市场"看到的 DataPortal：day 收盘时刻（开盘价、收盘价、当天的拆股和分红都可见）。只给券商模拟用，不给算法。"""
        return self.base.at(datetime.combine(day, cal.close_time(day)))

    def security_of(self, symbol: Symbol):
        return dict.get(self.algo.securities, symbol)

    def order_event(self, ev: OrderEvent) -> None:
        if _overrides(self.algo, "on_order_event"):
            kind = self._kind
            self._kind = "on_order_event"
            try:
                self.algo.on_order_event(ev)
            finally:
                self._kind = kind

    def on_set_date(self, which: str, d: date) -> None:
        fixed = self._fixed[which]
        label = "开始日期" if which == "start" else "结束日期"
        if fixed is None:
            setattr(self, which, d)
        elif fixed != d:
            self.log("LOG", f"引擎：算法里设的{label} {d} 不用，用传进来的 {fixed}")

    # —— 主循环 ——

    def run(self) -> None:
        algo = self.algo
        algo._bind(self, self.params)
        old = set_resolver(self)
        try:
            first = self.start or self.end or self.data_last_day or date.today()
            self.set_time(datetime.combine(first, time(0, 0)))
            self._run_event("initialize", algo.initialize)
            if self.end is None and self.start is not None and self.data_last_day is not None:
                self.end = self.data_last_day                 # 没写结束日期：跑到数据的最后一天（QC 默认跑到今天）
                self.log("LOG", f"引擎：没有结束日期，跑到数据的最后一天 {self.end}")
            if self.start is None or self.end is None:
                raise ValueError("没有起止日期：run_algorithm 没传，算法里也没有 set_start_date / set_end_date")
            if self._fixed["start"] is None or self._fixed["end"] is None:
                self.results.update_dates(self.start, self.end)
            if self.end < self.start:
                raise ValueError(f"结束日期 {self.end} 早于开始日期 {self.start}")
            self.sessions = cal.sessions_between(self.start, self.end)
            if not self.sessions:
                self.log("LOG", f"引擎：{self.start} 到 {self.end} 之间没有交易日")
            day = None
            try:
                for day in self.sessions:
                    self._day_events(day)
                    self._save_insights(day)
            except StopAlgorithm:
                self.log("LOG", "引擎：算法调了 quit()，提前结束")
            if day is not None:
                self._save_insights(day)                       # quit() 之前那一天发的
            last = self.sessions[-1] if self.sessions else self.end
            self.set_time(datetime.combine(last, clock.END_OF_DAY))
            self._run_event("on_end_of_algorithm", algo.on_end_of_algorithm)
            self._save_insights(last)
        finally:
            set_resolver(old)

    def _day_events(self, day: date) -> None:
        trading = self.data_last_day is not None and day <= self.data_last_day
        opened = False
        for ev in self._timeline(day):
            if trading and not opened and ev.at.time() >= OPEN_TIME:
                self._market_open(day)
                opened = True
            self.set_time(ev.at)
            self._run_event(ev.kind, ev.call)
        if trading:
            if not opened:
                self._market_open(day)
            self.set_time(datetime.combine(day, clock.END_OF_DAY))
            self.broker.market_close(day)

    def _save_insights(self, day: date) -> None:
        """这一天新发的看法记进运行目录（insights/<日期>.json）。"""
        fw = self.algo._framework
        if fw.emitted:
            self.results.save_insights(day, fw.emitted)
            fw.emitted = []

    def _market_open(self, day: date) -> None:
        self.set_time(datetime.combine(day, OPEN_TIME))
        self._kind = "开盘成交"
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
            self.log("ERROR", f"{kind} 抛出异常：{e!r}")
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
        if not has_bar:
            self._once("no-bar", f"引擎：数据只到 {last}，{day} 及以后没有日线，跳过 on_data 和 on_end_of_day")
        for ev in algo.schedule.events:
            if ev.time_rule.every is not None and ev.time_rule.every < MIN_EVERY:
                self._once(f"every-{ev.seq}", f"引擎：定时事件 {ev.name} 的间隔 {ev.time_rule.every} 小于 30 分钟，"
                                              "日线引擎里按 30 分钟算")
        wants = _overrides(algo, "on_data") or algo._framework.used          # 用四步框架的：每天收盘跑一遍
        on_data = (lambda: self._on_data(day)) if has_bar and wants else None
        eod = self._end_of_day if has_bar and _overrides(algo, "on_end_of_day") else None
        return clock.timeline(day, select=select, scheduled=algo.schedule.events, on_data=on_data, end_of_day=eod)

    # —— 股票池 ——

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
                    raise TypeError(f"选择函数要返回 Symbol 的列表，里面有 {type(s).__name__}")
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
            self._kind = "四步框架：股票池变了"
            algo._framework.on_securities_changed(changes)

    # —— 日线 ——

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
            self._kind = "四步框架"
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

    # —— 结束 ——

    def trading_report(self) -> dict[str, str]:
        """下过单的运行：把每天的账户写成 equity.csv、成交写成 trades.csv，算统计和图（statistics.py）。
        没下过单（评级类的算法）什么都不写，返回空。"""
        b = self.broker
        if not b.orders:
            return {}
        import pandas as pd

        from .statistics import summarize
        run_dir = self.results.run_dir
        eq = pd.DataFrame([vars(d) for d in b.days], columns=["day", "cash", "holdings", "equity"])
        bench = self._benchmark_prices([d.day for d in b.days])
        if bench is not None:
            eq["benchmark"] = eq["day"].map(lambda d: bench.get(pd.Timestamp(d)))
        eq.to_csv(run_dir / "equity.csv", index=False)
        pd.DataFrame([vars(f) for f in b.fills],
                     columns=["day", "order_id", "symbol", "sid", "quantity", "price", "fee", "tag"]
                     ).to_csv(run_dir / "trades.csv", index=False)
        if eq.empty:
            return {"成交笔数": str(len(b.fills))}
        stats, charts = summarize(eq.set_index("day")["equity"], b.start_cash,
                                  None if bench is None else bench.set_axis([t.date() for t in bench.index]),
                                  traded=b.traded, fees=sum(f.fee for f in b.fills), dividends=b.dividends,
                                  fills=sum(1 for f in b.fills if f.order_id))
        for chart, series in charts.items():
            self.results.charts.setdefault(chart, {}).update(series)
        return stats

    def _benchmark_prices(self, days: list[date]):
        """基准（set_benchmark 设的，默认 SPY）的全收益价格：从第一天前一个交易日到最后一天。"""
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
