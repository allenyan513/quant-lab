"""四步框架（2026-11-26，QC 的 Algorithm Framework）：把一个交易策略拆成几块，每块可以单独换。

    选股   UniverseSelectionModel        股票池：挑哪些股票进来看（可以不用，直接 add_universe / add_equity）
           AlphaModel                    对池子里的股票给看法：Insight（看多、看空、多久有效、多强）
    组合   PortfolioConstructionModel    看法变成目标仓位（每只占总资产多少，换算成股数）
    风控   RiskManagementModel           改目标仓位：单只亏太多就卖、整体回撤太大就清仓……
    执行   ExecutionModel                目标仓位变成订单

用法和 QC 一样：

    self.set_universe_selection(FundamentalUniverseSelectionModel(选择函数))
    self.set_alpha(MyAlpha())                                    # 或 add_alpha：几个 Alpha 的看法合在一起
    self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
    self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.15))
    self.set_execution(ImmediateExecutionModel())

**什么时候跑**：每个交易日收盘、日线到了以后（on_data 之后）跑一遍：Alpha 出新看法 → 组合出目标（只在有效的看法
真的变了时：每只最新的看多、看空、weight、confidence 有变化；"不动"的看法过期不算）→ 风控每天都看 → 执行下单。单子按成交规则（brokerage.py）下一个交易日开盘成交。
股票池有变化时（选股在每天 00:00）通知 Alpha 和组合的 on_securities_changed。

**PortfolioTarget 的数量**：框架里是**股数**（`PortfolioTarget.percent(algorithm, symbol, 0.05)` 按总资产换算成股数，
和 QC 一样）；`set_holdings([PortfolioTarget(…)])` 里是比例，也和 QC 一样。

每个现成的模型都可以继承了改；写自己的只要实现对应的方法（update / create_targets / manage_risk / execute）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import IntEnum
from itertools import count

from .brokerage import PortfolioTarget
from .symbol import Symbol

_ids = count(1)


# —— Insight：对一只股票的看法 ——

class InsightType(IntEnum):
    PRICE = 0
    VOLATILITY = 1


class InsightDirection(IntEnum):
    DOWN = -1
    FLAT = 0
    UP = 1


@dataclass
class Insight:
    """一个看法：symbol 在 period 这么久里会涨（UP）、跌（DOWN）还是不动（FLAT）。
    magnitude 预期涨跌幅（排名类的策略放分数：越大越看好）、confidence 有多确定、weight 想给多少仓位：
    都可以不给，看组合模型用不用。tag 一句话备注（比如没打分的原因）。"""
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
        """QC 的写法：Insight.price(symbol, timedelta(days=30), InsightDirection.UP)。period 也可以是天数。"""
        if not isinstance(period, timedelta):
            period = timedelta(days=float(period))
        return Insight(symbol, period, InsightType.PRICE, InsightDirection(direction), magnitude, confidence,
                       source_model, weight, tag)

    def is_active(self, utc_time: datetime) -> bool:
        return self.close_time_utc is None or utc_time < self.close_time_utc

    def is_expired(self, utc_time: datetime) -> bool:
        return not self.is_active(utc_time)


# —— 五个部件的基类（什么都不做）——

class UniverseSelectionModel:
    """股票池。"""

    def select(self, algorithm, fundamental):
        return []


class FundamentalUniverseSelectionModel(UniverseSelectionModel):
    """按基本面挑股票池：给一个函数 f(list[Fundamental]) -> list[Symbol]，或者继承了改 select。"""

    def __init__(self, selector=None):
        self._selector = selector

    def select(self, algorithm, fundamental):
        if self._selector is None:
            raise NotImplementedError("FundamentalUniverseSelectionModel needs a selection function, or a subclass that implements select")
        return self._selector(fundamental)


class ManualUniverseSelectionModel(UniverseSelectionModel):
    """固定的几只（代码或 Symbol）。"""

    def __init__(self, symbols):
        self.symbols = list(symbols)


class AlphaModel:
    """出看法。update 每天收盘调一次，返回新的 Insight（没有就返回 []）。"""

    name: str | None = None

    def update(self, algorithm, data) -> list[Insight]:
        return []

    def on_securities_changed(self, algorithm, changes) -> None:
        pass


class NullAlphaModel(AlphaModel):
    pass


class PortfolioConstructionModel:
    """看法变成目标仓位。create_targets 收到这一刻还有效的全部看法（不只是新的），返回目标（股数）。
    只在看法有变化（来了新的、有过期的）时调。"""

    def create_targets(self, algorithm, insights: list[Insight]) -> list[PortfolioTarget]:
        return []

    def on_securities_changed(self, algorithm, changes) -> None:
        pass


class NullPortfolioConstructionModel(PortfolioConstructionModel):
    pass


class RiskManagementModel:
    """改目标仓位。manage_risk 每天调，收到这次组合给的目标（没有新目标时是空的），返回要改的目标（股数）。"""

    def manage_risk(self, algorithm, targets: list[PortfolioTarget]) -> list[PortfolioTarget]:
        return []


class NullRiskManagementModel(RiskManagementModel):
    pass


class ExecutionModel:
    """目标仓位变成订单。"""

    def execute(self, algorithm, targets: list[PortfolioTarget]) -> None:
        pass


class NullExecutionModel(ExecutionModel):
    pass


# —— 现成的组合模型 ——

def _weights_to_targets(algorithm, weights: dict[Symbol, float], held: set[Symbol]) -> list[PortfolioTarget]:
    """比例 → 股数的目标；以前有、现在没有看法的，目标是 0（卖掉）。"""
    out = [PortfolioTarget.percent(algorithm, s, w) for s, w in weights.items()]
    out += [PortfolioTarget(s, 0) for s in held if s not in weights]
    return [t for t in out if t is not None]


class EqualWeightingPortfolioConstructionModel(PortfolioConstructionModel):
    """有看法的每只一样多：看多 +1/n、看空 −1/n（n = 看多加看空的只数），不动的 0。"""

    def create_targets(self, algorithm, insights):
        latest = _latest_by_symbol(insights)
        active = {s: i for s, i in latest.items() if i.direction != InsightDirection.FLAT}
        n = len(active)
        weights = {s: int(i.direction) / n for s, i in active.items()} if n else {}
        weights.update({s: 0.0 for s, i in latest.items() if i.direction == InsightDirection.FLAT})
        return _weights_to_targets(algorithm, weights, set(algorithm.portfolio.holdings()))


class InsightWeightingPortfolioConstructionModel(PortfolioConstructionModel):
    """按看法的 weight 分仓（方向决定正负）；weight 加起来超过 1 就等比例缩到 1。没给 weight 的不算。"""

    def create_targets(self, algorithm, insights):
        latest = _latest_by_symbol(insights)
        raw = {s: int(i.direction) * abs(i.weight) for s, i in latest.items() if i.weight is not None}
        total = sum(abs(w) for w in raw.values())
        scale = 1 / total if total > 1 else 1.0
        return _weights_to_targets(algorithm, {s: w * scale for s, w in raw.items()},
                                   set(algorithm.portfolio.holdings()))


class ConfidenceWeightingPortfolioConstructionModel(PortfolioConstructionModel):
    """按看法的 confidence 分仓，规则同 InsightWeighting。"""

    def create_targets(self, algorithm, insights):
        latest = _latest_by_symbol(insights)
        raw = {s: int(i.direction) * abs(i.confidence) for s, i in latest.items() if i.confidence is not None}
        total = sum(abs(w) for w in raw.values())
        scale = 1 / total if total > 1 else 1.0
        return _weights_to_targets(algorithm, {s: w * scale for s, w in raw.items()},
                                   set(algorithm.portfolio.holdings()))


def _latest_by_symbol(insights: list[Insight]) -> dict[Symbol, Insight]:
    """同一只有好几个看法时用最新的。"""
    out: dict[Symbol, Insight] = {}
    for i in insights:
        cur = out.get(i.symbol)
        if cur is None or (i.generated_time_utc or datetime.min) >= (cur.generated_time_utc or datetime.min):
            out[i.symbol] = i
    return out


# —— 现成的风控 ——

class MaximumDrawdownPercentPerSecurity(RiskManagementModel):
    """单只从成本亏了 maximum_drawdown_percent（默认 5%）就卖掉。"""

    def __init__(self, maximum_drawdown_percent: float = 0.05):
        self.maximum_drawdown_percent = abs(maximum_drawdown_percent)

    def manage_risk(self, algorithm, targets):
        out = []
        for s, h in algorithm.portfolio.holdings().items():
            if h.unrealized_profit_percent < -self.maximum_drawdown_percent:
                out.append(PortfolioTarget(s, 0))
        return out


class MaximumUnrealizedProfitPercentPerSecurity(RiskManagementModel):
    """单只赚了 maximum_unrealized_profit_percent（默认 5%）就卖掉（止盈）。"""

    def __init__(self, maximum_unrealized_profit_percent: float = 0.05):
        self.maximum_unrealized_profit_percent = abs(maximum_unrealized_profit_percent)

    def manage_risk(self, algorithm, targets):
        return [PortfolioTarget(s, 0) for s, h in algorithm.portfolio.holdings().items()
                if h.unrealized_profit_percent > self.maximum_unrealized_profit_percent]


class MaximumDrawdownPercentPortfolio(RiskManagementModel):
    """总资产从起点（is_trailing=True 时从最高点）回撤了 maximum_drawdown_percent（默认 5%）就全部清仓，然后从当下重新算。"""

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


class MaximumSecurityWeight(RiskManagementModel):
    """平台的扩展（QC 没有）：单只的目标不超过总资产的 max_weight（默认 10%），超了的按上限算。"""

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


# —— 现成的执行 ——

class ImmediateExecutionModel(ExecutionModel):
    """目标一次调到位：目标股数 − 现在的持仓 − 已经挂着的单，用市价单补上。"""

    def execute(self, algorithm, targets):
        for t in targets:
            s = t.symbol
            pending = sum(o.quantity for o in algorithm.transactions.get_open_orders(s))
            q = math.trunc(t.quantity) - algorithm.portfolio[s].quantity - pending
            if q:
                algorithm.market_order(s, q, tag=t.tag or "framework")


# —— 把五块串起来（引擎每天收盘调 step）——

class Framework:
    """一个算法的框架部件和这一刻还有效的看法。"""

    def __init__(self, algorithm):
        self.algorithm = algorithm
        self.alphas: list[AlphaModel] = []
        self.pcm: PortfolioConstructionModel = NullPortfolioConstructionModel()
        self.risks: list[RiskManagementModel] = []
        self.execution: ExecutionModel = ImmediateExecutionModel()
        self.insights: list[Insight] = []
        # 还没记进运行目录的新看法和出看法时看得到哪一天的数据（引擎每天结束时取走，写 insights/<日期>.json）
        self.emitted: list[tuple[Insight, object]] = []
        self.used = False                         # 设过任何一块就是在用框架：引擎每天收盘调 step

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
            self._flat_new = True                 # 新来的"不动"：签名可能不变（那只本来就不在），但要卖掉它

    @staticmethod
    def _signature(insights: list[Insight]) -> frozenset:
        """每只最新的看法里，会影响仓位的那些（不是"不动"的）：方向、weight、confidence。它变了组合才重新算。"""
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
        # 有效的看法变了（新来的、看多的过期了、改成"不动"了）才重新出目标：每天按收盘价微调回等权只会白交手续费
        changed = sig != getattr(self, "_last", None) or getattr(self, "_flat_new", False)
        self._last, self._flat_new = sig, False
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
