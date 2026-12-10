"""Four-step framework (2026-11-26; QC's Algorithm Framework): split a trading strategy into pieces, each of which can be swapped on its own.

    Universe  UniverseSelectionModel        stock pool: which stocks to look at (optional; can use add_universe / add_equity directly)
               AlphaModel                    gives views on the stocks in the pool: Insight (up, down, for how long, how strongly)
    Portfolio PortfolioConstructionModel    turns views into target positions (each one's share of total assets, converted to shares)
    Risk      RiskManagementModel           adjusts target positions: sell when one loses too much, liquidate when the drawdown is too big, ...
    Execution ExecutionModel                turns target positions into orders

Usage is the same as QC:

    self.set_universe_selection(FundamentalUniverseSelectionModel(select_function))
    self.set_alpha(MyAlpha())                                    # or add_alpha: several Alphas' views are combined
    self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
    self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.15))
    self.set_execution(ImmediateExecutionModel())

**When it runs**: every trading day after the close, once the daily bar has arrived (after on_data): Alpha produces new views -> Portfolio produces targets (only when the effective views
really changed: any one's latest up/down, weight or confidence differs; an expired "flat" view does not count; or when its
rebalance timetable is due) -> Risk looks every day -> Execution places orders. Orders fill at the next trading day's open under the fill rules (brokerage.py).
When the pool changes (selection runs every day at 00:00), Alpha and Portfolio get on_securities_changed.

**PortfolioTarget quantity**: in the framework it is **shares** (`PortfolioTarget.percent(algorithm, symbol, 0.05)` converts from a fraction of total assets,
same as QC); in `set_holdings([PortfolioTarget(...)])` it is a fraction, also same as QC.

Each ready-made model can be subclassed and changed; to write your own, just implement the matching method (update / create_targets / manage_risk / execute).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import IntEnum
from itertools import count

from .brokerage import PortfolioTarget
from .symbol import Resolution, Symbol

_ids = count(1)


# -- Insight: a view on one stock --

class InsightType(IntEnum):
    PRICE = 0
    VOLATILITY = 1


class InsightDirection(IntEnum):
    DOWN = -1
    FLAT = 0
    UP = 1


@dataclass
class Insight:
    """An insight: over `period`, symbol will rise (UP), fall (DOWN) or stay flat (FLAT).
    magnitude is the expected move (ranking strategies put a score here: bigger means more bullish), confidence is how sure, weight is how much position to give:
    all optional, up to whether the portfolio model uses them. tag is a one-line note (e.g. why it was not scored)."""
    symbol: Symbol
    period: timedelta
    type: InsightType = InsightType.PRICE
    direction: InsightDirection = InsightDirection.UP
    magnitude: float | None = None
    confidence: float | None = None
    source_model: str | None = None
    weight: float | None = None
    tag: str | None = None
    generated_time_utc: datetime | None = None
    close_time_utc: datetime | None = None
    id: int = field(default_factory=lambda: next(_ids))

    @staticmethod
    def price(symbol, period, direction, magnitude=None, confidence=None, source_model=None, weight=None,
              tag=None) -> Insight:
        """QC style: Insight.price(symbol, timedelta(days=30), InsightDirection.UP). period can also be a number of days."""
        if not isinstance(period, timedelta):
            period = timedelta(days=float(period))
        return Insight(symbol, period, InsightType.PRICE, InsightDirection(direction), magnitude, confidence,
                       source_model, weight, tag)

    def is_active(self, utc_time: datetime) -> bool:
        return self.close_time_utc is None or utc_time < self.close_time_utc

    def is_expired(self, utc_time: datetime) -> bool:
        return not self.is_active(utc_time)


# -- Base classes for the five parts (do nothing) --

class UniverseSelectionModel:
    """The stock pool."""

    def select(self, algorithm, fundamental):
        return []


class FundamentalUniverseSelectionModel(UniverseSelectionModel):
    """Pick the pool by fundamentals: give a function f(list[Fundamental]) -> list[Symbol], or subclass and change select."""

    def __init__(self, selector=None):
        self._selector = selector

    def select(self, algorithm, fundamental):
        if self._selector is None:
            raise NotImplementedError("FundamentalUniverseSelectionModel needs a selection function, or a subclass that implements select")
        return self._selector(fundamental)


class ManualUniverseSelectionModel(UniverseSelectionModel):
    """A fixed few (symbols or Symbol objects)."""

    def __init__(self, symbols):
        self.symbols = list(symbols)


class AlphaModel:
    """Produces views. update is called once a day at the close and returns new Insights ([] if none)."""

    name: str | None = None

    def update(self, algorithm, data) -> list[Insight]:
        return []

    def on_securities_changed(self, algorithm, changes) -> None:
        pass


class NullAlphaModel(AlphaModel):
    pass


class PortfolioConstructionModel:
    """Turns views into target positions. create_targets receives all the views still valid at this moment (not only the new ones) and returns targets (in shares).
    Called only when the views changed (new ones arrived or some expired), unless every_close is True: then at every close, and the model decides itself when to rebalance."""

    every_close = False
    # Platform extension: before create_targets the framework looks up, in one query, the last bars of every stock with an
    # active insight (and every holding). A model that prices only a few of them sets this False and looks up its own (TopRank).
    prefetch_insights = True
    _timetable = None
    _rebalance_at: datetime | None = None
    _rebalanced = False

    def __init__(self, rebalance=None):
        """QC's `rebalance`: also rebalance on a timetable, not only when the views change. A timedelta
        (timedelta(days=7): weekly), Resolution.DAILY, or a function(now) -> the next rebalance time (None: no more
        rebalancing by time). `now` is the exchange's time (QC passes UTC, which moves a weekly rebalance a day at
        daylight saving changes). With self.settings.rebalance_portfolio_on_insight_changes = False the timetable is the
        only trigger: new views wait for the next rebalance (QC the same); without a timetable that setting does
        nothing here. A subclass with its own __init__ passes it on: super().__init__(rebalance)."""
        self._timetable = rebalance

    def create_targets(self, algorithm, insights: list[Insight]) -> list[PortfolioTarget]:
        return []

    def rebalance_due(self, now: datetime) -> bool:
        """True on the first call and whenever the timetable's time has come; then the next time is set. False when
        there is no timetable."""
        r = self._timetable
        if r is None or (self._rebalanced and (self._rebalance_at is None or now < self._rebalance_at)):
            return False
        if isinstance(r, timedelta):
            nxt = now + r
        elif r == Resolution.DAILY:
            nxt = now + timedelta(days=1)
        elif callable(r):
            nxt = r(now)
        else:
            raise TypeError(f"rebalance must be a timedelta, Resolution.DAILY or a function, not {r!r}")
        self._rebalanced, self._rebalance_at = True, nxt
        return True

    def on_securities_changed(self, algorithm, changes) -> None:
        pass


class NullPortfolioConstructionModel(PortfolioConstructionModel):
    pass


class RiskManagementModel:
    """Adjusts target positions. manage_risk is called every day; it receives the targets the portfolio just produced (empty when there are none) and returns the targets to change (in shares)."""

    def manage_risk(self, algorithm, targets: list[PortfolioTarget]) -> list[PortfolioTarget]:
        return []


class NullRiskManagementModel(RiskManagementModel):
    pass


class ExecutionModel:
    """Turns target positions into orders."""

    def execute(self, algorithm, targets: list[PortfolioTarget]) -> None:
        pass


class NullExecutionModel(ExecutionModel):
    pass


# -- Ready-made portfolio models --

def _weights_to_targets(algorithm, weights: dict[Symbol, float], held: set[Symbol]) -> list[PortfolioTarget]:
    """Fraction -> shares target; anything that had a view before and has none now gets target 0 (sold)."""
    out = [PortfolioTarget.percent(algorithm, s, w) for s, w in weights.items()]
    out += [PortfolioTarget(s, 0) for s in held if s not in weights]
    return [t for t in out if t is not None]


class EqualWeightingPortfolioConstructionModel(PortfolioConstructionModel):
    """Every stock with a view gets the same amount: up +1/n, down -1/n (n = number of ups plus downs), flat 0."""

    def create_targets(self, algorithm, insights):
        latest = _latest_by_symbol(insights)
        active = {s: i for s, i in latest.items() if i.direction != InsightDirection.FLAT}
        n = len(active)
        weights = {s: int(i.direction) / n for s, i in active.items()} if n else {}
        weights.update({s: 0.0 for s, i in latest.items() if i.direction == InsightDirection.FLAT})
        return _weights_to_targets(algorithm, weights, set(algorithm.portfolio.holdings()))


class InsightWeightingPortfolioConstructionModel(PortfolioConstructionModel):
    """Split by the view's weight (direction sets the sign); if the weights sum to more than 1, scale them down proportionally to 1. Views without a weight do not count."""

    def create_targets(self, algorithm, insights):
        latest = _latest_by_symbol(insights)
        raw = {s: int(i.direction) * abs(i.weight) for s, i in latest.items() if i.weight is not None}
        total = sum(abs(w) for w in raw.values())
        scale = 1 / total if total > 1 else 1.0
        return _weights_to_targets(algorithm, {s: w * scale for s, w in raw.items()},
                                   set(algorithm.portfolio.holdings()))


class ConfidenceWeightingPortfolioConstructionModel(PortfolioConstructionModel):
    """Split by the view's confidence, same rules as InsightWeighting."""

    def create_targets(self, algorithm, insights):
        latest = _latest_by_symbol(insights)
        raw = {s: int(i.direction) * abs(i.confidence) for s, i in latest.items() if i.confidence is not None}
        total = sum(abs(w) for w in raw.values())
        scale = 1 / total if total > 1 else 1.0
        return _weights_to_targets(algorithm, {s: w * scale for s, w in raw.items()},
                                   set(algorithm.portfolio.holdings()))


class TopRankPortfolioConstructionModel(PortfolioConstructionModel):
    """Platform extension (not in QC), for ranking strategies that score the whole pool and put the score in magnitude: of the latest batch of views
    (the ones issued at the most recent moment), the `top` UP views with the largest magnitude, equal weight; everything else held is sold.
    Rebalances on the first batch, then on every `every`-th new batch (daily views with every=7 = every 7 trading days); in between it returns
    no targets, so positions (and what risk management sold) are left alone. Older views and FLAT views are ignored."""

    every_close = True                        # a new batch can carry the same up/down views as the last one, only new scores
    prefetch_insights = False                 # it prices only its `top` picks, on rebalance days: those are looked up below

    def __init__(self, top: int = 20, every: int = 1):
        self.top, self.every = max(1, int(top)), max(1, int(every))
        self._batch: datetime | None = None
        self._batches = 0

    def create_targets(self, algorithm, insights):
        latest = max((i.generated_time_utc for i in insights if i.generated_time_utc), default=None)
        if latest is None or latest == self._batch:
            return []
        self._batch, self._batches = latest, self._batches + 1
        if (self._batches - 1) % self.every:
            return []
        ups = [i for i in insights if i.generated_time_utc == latest and i.direction == InsightDirection.UP
               and i.magnitude is not None and math.isfinite(i.magnitude)]
        best = sorted(ups, key=lambda i: -i.magnitude)[:self.top]
        _prefetch(algorithm, [i.symbol for i in best])
        weights = {i.symbol: 1 / len(best) for i in best}
        return _weights_to_targets(algorithm, weights, set(algorithm.portfolio.holdings()))


def _prefetch(algorithm, symbols) -> None:
    """Look up the last bars of these stocks and every holding in one query, before they are priced one by one (each lookup
    that misses the day's cache is its own query). The same bars a lookup one by one gets, so prices and targets are the same."""
    ctx = getattr(algorithm, "_ctx", None)
    if not hasattr(ctx, "prefetch_bars"):
        return
    sids = {s.id.sid for s in symbols}
    sids |= {h.symbol.id.sid for h in algorithm.portfolio.values() if h.quantity}
    ctx.prefetch_bars(sids)


def _latest_by_symbol(insights: list[Insight]) -> dict[Symbol, Insight]:
    """When one stock has several views, use the latest."""
    out: dict[Symbol, Insight] = {}
    for i in insights:
        cur = out.get(i.symbol)
        if cur is None or (i.generated_time_utc or datetime.min) >= (cur.generated_time_utc or datetime.min):
            out[i.symbol] = i
    return out


# -- Ready-made risk management --

class MaximumDrawdownPercentPerSecurity(RiskManagementModel):
    """Sell a single stock once it has lost maximum_drawdown_percent (default 5%) from cost."""

    def __init__(self, maximum_drawdown_percent: float = 0.05):
        self.maximum_drawdown_percent = abs(maximum_drawdown_percent)

    def manage_risk(self, algorithm, targets):
        out = []
        for s, h in algorithm.portfolio.holdings().items():
            if h.unrealized_profit_percent < -self.maximum_drawdown_percent:
                out.append(PortfolioTarget(s, 0))
        return out


class MaximumUnrealizedProfitPercentPerSecurity(RiskManagementModel):
    """Sell a single stock once it has gained maximum_unrealized_profit_percent (default 5%) (take profit)."""

    def __init__(self, maximum_unrealized_profit_percent: float = 0.05):
        self.maximum_unrealized_profit_percent = abs(maximum_unrealized_profit_percent)

    def manage_risk(self, algorithm, targets):
        return [PortfolioTarget(s, 0) for s, h in algorithm.portfolio.holdings().items()
                if h.unrealized_profit_percent > self.maximum_unrealized_profit_percent]


class MaximumDrawdownPercentPortfolio(RiskManagementModel):
    """Liquidate everything once total assets have drawn down maximum_drawdown_percent (default 5%) from the start (from the peak if is_trailing=True), then start counting again from that point."""

    def __init__(self, maximum_drawdown_percent: float = 0.05, is_trailing: bool = False):
        self.maximum_drawdown_percent = abs(maximum_drawdown_percent)
        self.is_trailing = is_trailing
        self._peak: float | None = None

    def manage_risk(self, algorithm, targets):
        value = algorithm.portfolio.total_portfolio_value
        if self._peak is None or (self.is_trailing and value > self._peak):
            self._peak = value
        if self._peak and value / self._peak - 1 < -self.maximum_drawdown_percent:
            self._peak = None
            return [PortfolioTarget(s, 0) for s in algorithm.portfolio.holdings()]
        return []


class TrailingStopRiskManagementModel(RiskManagementModel):
    """Sell a stock once it has fallen maximum_drawdown_percent (default 5%) from its highest price since it was bought
    (a short: risen that much from its lowest). The high starts at the cost and is followed at each close; a stock sold
    and bought again starts over. QC follows the holding's value instead of its price, so there buying more shares
    moves the high; here it does not."""

    def __init__(self, maximum_drawdown_percent: float = 0.05):
        self.maximum_drawdown_percent = abs(maximum_drawdown_percent)
        self._extreme: dict[Symbol, tuple[bool, float]] = {}          # stock -> (long?, best price since opened)

    def manage_risk(self, algorithm, targets):
        out = []
        holdings = algorithm.portfolio.holdings()
        for s in [s for s in self._extreme if s not in holdings]:
            del self._extreme[s]                                     # sold: forget its high
        for s, h in holdings.items():
            price, long = h.price, h.quantity > 0
            if not math.isfinite(price) or price <= 0:
                continue
            side, best = self._extreme.get(s, (None, None))
            if side is not long:
                best = h.average_price
            best = max(best, price) if long else min(best, price)
            self._extreme[s] = (long, best)
            if (price / best - 1 if long else best / price - 1) < -self.maximum_drawdown_percent:
                del self._extreme[s]
                out.append(PortfolioTarget(s, 0, tag=f"risk: down {self.maximum_drawdown_percent:.0%} from its peak"))
        return out


class MaximumSectorExposureRiskManagementModel(RiskManagementModel):
    """No sector above maximum_sector_exposure (default 20%) of total assets. When the new targets of a sector, with what
    is held there and not re-targeted, add up to more, every position of that sector is scaled down by the same ratio
    (QC the same). The sector is the stock's Morningstar sector known at the time (fundamentals' asset_classification),
    looked up once per stock; a stock with none is not counted. QC checks every sector at every step; here only the
    sectors Portfolio just produced targets for, so prices drifting alone do not trade."""

    def __init__(self, maximum_sector_exposure: float = 0.20):
        if maximum_sector_exposure <= 0:
            raise ValueError("maximum_sector_exposure must be above 0")
        self.maximum_sector_exposure = maximum_sector_exposure
        self._sector: dict[Symbol, float | None] = {}

    def _sectors(self, algorithm, symbols) -> None:
        missing = [s for s in symbols if s not in self._sector]
        if missing:
            for s, f in zip(missing, algorithm.fundamentals(missing), strict=True):
                code = f.asset_classification.morningstar_sector_code if f is not None else None
                self._sector[s] = code if code is not None and math.isfinite(code) else None

    def manage_risk(self, algorithm, targets):
        if not targets:
            return []
        holdings = algorithm.portfolio.holdings()
        quantity = {s: h.quantity for s, h in holdings.items()}
        quantity.update({t.symbol: t.quantity for t in targets})
        self._sectors(algorithm, list(quantity))
        touched = {self._sector[t.symbol] for t in targets} - {None}
        cap = self.maximum_sector_exposure * algorithm.portfolio.total_portfolio_value
        out = []
        for sector in touched:
            members = [s for s in quantity if self._sector[s] == sector and quantity[s]]
            price = {s: algorithm.portfolio[s].price for s in members}
            members = [s for s in members if math.isfinite(price[s]) and price[s] > 0]
            total = sum(abs(quantity[s]) * price[s] for s in members)
            if cap > 0 and total > cap:
                out += [PortfolioTarget(s, math.trunc(quantity[s] * cap / total), tag="risk: sector cap") for s in members]
        return out


class MaximumSecurityWeight(RiskManagementModel):
    """Platform extension (not in QC): a single stock's target does not exceed max_weight (default 10%) of total assets; anything over is capped."""

    def __init__(self, max_weight: float = 0.1):
        self.max_weight = abs(max_weight)

    def manage_risk(self, algorithm, targets):
        out = []
        value = algorithm.portfolio.total_portfolio_value
        for t in targets:
            price = algorithm.portfolio[t.symbol].price
            if not t.quantity or not math.isfinite(price) or price <= 0 or value <= 0:
                continue
            if abs(t.quantity * price) / value > self.max_weight:
                cap = PortfolioTarget.percent(algorithm, t.symbol, math.copysign(self.max_weight, t.quantity))
                if cap is not None:
                    out.append(cap)
        return out


# -- Ready-made execution --

class ImmediateExecutionModel(ExecutionModel):
    """Target reached in one go: target shares - current holding - orders already pending, filled with a market order.
    An order worth less than self.settings.minimum_order_margin_portfolio_percentage of total assets is skipped (QC's
    setting; its default is 0.1%, here 0 so results stay as they were), except one that sells a position entirely.
    Orders that shrink a position are placed first (QC orders targets by margin impact too), so a cash account counts their
    proceeds when it checks the buys."""

    def execute(self, algorithm, targets):
        settings = getattr(algorithm, "settings", None)
        smallest = getattr(settings, "minimum_order_margin_portfolio_percentage", 0.0) or 0.0
        smallest *= algorithm.portfolio.total_portfolio_value
        orders = []
        for t in targets:
            s = t.symbol
            now = algorithm.portfolio[s].quantity + sum(o.quantity for o in algorithm.transactions.get_open_orders(s))
            q = math.trunc(t.quantity) - now
            if q and smallest and math.trunc(t.quantity) and abs(q) * algorithm.portfolio[s].price < smallest:
                continue                          # too small to be worth a trade (a full sale always goes)
            if q:
                orders.append((abs(now + q) > abs(now), s, q, t.tag))
        for _, s, q, tag in sorted(orders, key=lambda x: x[0]):
            algorithm.market_order(s, q, tag=tag or "framework")


class AlgorithmSettings:
    """self.settings: the QC settings the framework reads. minimum_order_margin_portfolio_percentage: skip orders worth
    less than this share of total assets (0.01 = 1%; QC's default 0.001, here 0). rebalance_portfolio_on_insight_changes:
    with a Portfolio timetable (`rebalance`), False makes the timetable the only trigger."""

    def __init__(self):
        self.minimum_order_margin_portfolio_percentage = 0.0
        self.rebalance_portfolio_on_insight_changes = True


# -- Wiring the five parts together (the engine calls step at each close) --

class Framework:
    """An algorithm's framework parts and the views still valid at this moment."""

    def __init__(self, algorithm):
        self.algorithm = algorithm
        self.alphas: list[AlphaModel] = []
        self.pcm: PortfolioConstructionModel = NullPortfolioConstructionModel()
        self.risks: list[RiskManagementModel] = []
        self.execution: ExecutionModel = ImmediateExecutionModel()
        self.insights: list[Insight] = []
        # new views not yet written to the run directory, and which day's data was visible when they were produced (the engine takes them at the end of each day and writes insights/<date>.json)
        self.emitted: list[tuple[Insight, object]] = []
        self.used = False                         # if any part was set, the framework is in use: the engine calls step at each close

    def emit(self, insights: list[Insight], source: str | None = None) -> None:
        now = self.algorithm.utc_time
        seen = getattr(self.algorithm, "portal_visible_through", None)
        for i in insights:
            if not isinstance(i.symbol, Symbol):
                i.symbol = self.algorithm.symbol(i.symbol)
            i.generated_time_utc = now
            i.close_time_utc = now + i.period
            i.source_model = i.source_model or source
        self.insights.extend(insights)
        self.emitted.extend((i, seen) for i in insights)
        if any(i.direction == InsightDirection.FLAT for i in insights):
            self._flat_new = True                 # a new "flat": the signature may not change (it was not there already), but it must be sold

    @staticmethod
    def _signature(insights: list[Insight]) -> frozenset:
        """Of each stock's latest view, the ones that affect positions (not "flat"): direction, weight, confidence. Portfolio is recomputed only when it changes."""
        return frozenset((s, int(i.direction), i.weight, i.confidence)
                         for s, i in _latest_by_symbol(insights).items() if i.direction != InsightDirection.FLAT)

    def step(self, data) -> None:
        algo = self.algorithm
        for a in self.alphas:
            new = a.update(algo, data) or []
            if new:
                self.emit(list(new), a.name or type(a).__name__)
        now = algo.utc_time
        self.insights = [i for i in self.insights if i.is_active(now)]
        sig = self._signature(self.insights)
        # re-produce targets only when the effective views changed (new ones, bullish ones expired, changed to "flat"): rebalancing to equal weight at each close only wastes fees
        views = sig != getattr(self, "_last", None) or getattr(self, "_flat_new", False)
        if self.pcm._timetable is not None and not getattr(getattr(algo, "settings", None),
                                                           "rebalance_portfolio_on_insight_changes", True):
            views = False                         # the timetable is the only trigger
        # by the exchange's clock, not UTC: a weekly timetable stays on the same weekday across daylight saving changes
        changed = self.pcm.rebalance_due(algo.time) or views or self.pcm.every_close
        self._last, self._flat_new = sig, False
        if changed:
            _prefetch(algo, [i.symbol for i in self.insights] if self.pcm.prefetch_insights else [])
        targets = self.pcm.create_targets(algo, self.insights) if changed else []
        changes: dict[Symbol, PortfolioTarget] = {t.symbol: t for t in targets}
        for r in self.risks:
            for t in r.manage_risk(algo, list(changes.values())) or []:
                changes[t.symbol] = t
        if changes:
            self.execution.execute(algo, list(changes.values()))

    def on_securities_changed(self, changes) -> None:
        for a in self.alphas:
            a.on_securities_changed(self.algorithm, changes)
        self.pcm.on_securities_changed(self.algorithm, changes)
