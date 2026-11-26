"""四步框架（quantlab/engine/framework.py）：看法 → 目标仓位 → 风控 → 下单，每天收盘跑一遍，下一个开盘成交。"""
import csv
import math
from datetime import date

import pytest

from quantlab.data.portal import DataPortal
from quantlab.testing import cases as K


def rows(out, name):
    with open(out.run_dir / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


HEAD = """
class Once(AlphaModel):
    \"\"\"第一次被调时出给定的看法，之后什么都不出。\"\"\"
    def __init__(self, make):
        self.make, self.done = make, False
    def update(self, algorithm, data):
        if self.done:
            return []
        self.done = True
        return self.make(algorithm)

def no_cost(s):
    s.set_fee_model(ConstantFeeModel(0))
    s.set_slippage_model(NullSlippageModel())
"""


def test_up_insight_buys_next_open_and_expiry_sells(runner, store):
    """看多 SPY 5 天：3/4 收盘出看法 → 3/5 开盘买到总资产的 99.75%；看法 3/9（周六）16:00 过期，
    下一个收盘（3/11）框架看到过期 → 3/12 开盘卖掉。"""
    code = HEAD + """
class T(QCAlgorithm):
    def initialize(self):
        self.set_security_initializer(no_cost)
        self.spy = self.add_equity("SPY").symbol
        self.set_alpha(Once(lambda a: [Insight.price(self.spy, timedelta(days=5), InsightDirection.UP)]))
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 15))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    assert [(x["day"], float(x["quantity"]) > 0) for x in t] == [("2024-03-05", True), ("2024-03-12", False)]
    close = DataPortal(store).at(date(2024, 3, 5)).prices([K.SPY], ("close",), bars=1, adjust="raw")["close"].iloc[0]
    assert float(t[0]["quantity"]) == math.trunc(100_000 * 0.9975 / close)
    assert float(t[1]["quantity"]) == -float(t[0]["quantity"])


def test_flat_insight_sells_and_equal_weight_splits(runner):
    """两只看多：各一半；然后其中一只改成"不动"：它卖掉，另一只调到全部。"""
    code = HEAD + """
class Two(AlphaModel):
    def __init__(self):
        self.n = 0
    def update(self, algorithm, data):
        self.n += 1
        a, b = algorithm.symbol("SPY"), algorithm.symbol("QQQ")
        if self.n == 1:
            return [Insight.price(a, 30, InsightDirection.UP), Insight.price(b, 30, InsightDirection.UP)]
        if self.n == 4:
            return [Insight.price(b, 30, InsightDirection.FLAT)]
        return []

class T(QCAlgorithm):
    def initialize(self):
        self.set_security_initializer(no_cost)
        self.add_equity("SPY"); self.add_equity("QQQ")
        self.set_alpha(Two())
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
    def on_end_of_algorithm(self):
        v = self.portfolio.total_portfolio_value
        self.log(f"SPY 占 {self.portfolio['SPY'].holdings_value / v:.2f}，QQQ {self.portfolio['QQQ'].quantity:g} 股")
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 12))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    first = [x for x in t if x["day"] == "2024-03-05"]
    assert {x["symbol"] for x in first} == {"SPY", "QQQ"}
    assert "QQQ 0 股" in out.log() and ("SPY 占 0.99" in out.log() or "SPY 占 1.00" in out.log())


def test_risk_models_cut_losers_and_cap_weights(runner):
    """单只亏一点点（门槛调到 0.01%）就卖：MaximumDrawdownPercentPerSecurity；单只目标不超过 30%：MaximumSecurityWeight。"""
    code = HEAD + """
class T(QCAlgorithm):
    def initialize(self):
        self.set_security_initializer(no_cost)
        self.spy = self.add_equity("SPY").symbol
        self.set_alpha(Once(lambda a: [Insight.price(self.spy, 60, InsightDirection.UP)]))
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
        self.add_risk_management(MaximumSecurityWeight(0.3))
        self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.0001))
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 4, 30))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    eq = rows(out, "equity.csv")
    first = next(e for e in eq if e["day"] == t[0]["day"])
    assert 0.25 < float(first["holdings"]) / float(first["equity"]) <= 0.3            # 封顶 30%，不是全部
    assert len(t) >= 2 and float(t[1]["quantity"]) < 0                                 # 跌了一点就卖


def test_emit_insights_and_securities_changed(runner):
    """不用 Alpha 模型、在算法里直接 emit_insights；股票池变了会通知 Alpha 的 on_securities_changed。"""
    code = HEAD + """
class Watch(AlphaModel):
    def on_securities_changed(self, algorithm, changes):
        algorithm.log(f"池子里多了 {len(changes.added_securities)} 只")

class T(QCAlgorithm):
    def initialize(self):
        self.set_security_initializer(no_cost)
        self.set_universe_selection(FundamentalUniverseSelectionModel(
            lambda f: [x.symbol for x in sorted(f, key=lambda x: -(x.market_cap or 0))[:3]]))
        self.set_alpha(Watch())
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
        self.schedule.on(self.date_rules.on(2024, 3, 5), self.time_rules.at(12, 0), self.go)
    def go(self):
        self.emit_insights([Insight.price(s, 10, InsightDirection.UP) for s in list(self.securities.keys())[:2]])
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 8))
    assert r.status == "completed", r.error
    assert "池子里多了 3 只" in out.log()
    t = rows(out, "trades.csv")
    assert len(t) == 2 and {x["day"] for x in t} == {"2024-03-06"}                    # 3/5 收盘出目标 → 3/6 开盘


def test_portfolio_target_percent_is_shares_and_insight_weighting(runner):
    code = HEAD + """
class T(QCAlgorithm):
    def initialize(self):
        self.set_security_initializer(no_cost)
        self.spy = self.add_equity("SPY").symbol
        self.qqq = self.add_equity("QQQ").symbol
        t = PortfolioTarget.percent(self, self.spy, 0.5)
        self.log(f"一半是 {t.quantity:g} 股，价格 {self.portfolio[self.spy].price:.2f}")
        self.set_alpha(Once(lambda a: [Insight.price(self.spy, 30, InsightDirection.UP, weight=0.9),
                                       Insight.price(self.qqq, 30, InsightDirection.UP, weight=0.9)]))
        self.set_portfolio_construction(InsightWeightingPortfolioConstructionModel())
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 8))
    assert r.status == "completed", r.error
    import re
    m = re.search(r"一半是 (\d+) 股，价格 ([\d.]+)", out.log())
    assert int(m.group(1)) == math.trunc(100_000 * 0.9975 * 0.5 / float(m.group(2)))
    eq = rows(out, "equity.csv")
    last = eq[-1]
    assert 0.95 < float(last["holdings"]) / float(last["equity"]) <= 1.0              # 0.9 + 0.9 > 1：缩到一共 100%


def test_framework_is_quiet_when_unused(runner):
    """没设框架的算法照旧：没有 on_data 也不会多出收盘事件，不下单。"""
    code = """
class Q(QCAlgorithm):
    def initialize(self):
        self.add_equity("SPY")
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 6))
    assert r.status == "completed" and not (out.run_dir / "trades.csv").exists()


@pytest.mark.parametrize("name", ["momentum_framework", "momentum_top20"])
def test_example_strategies_run(runner, name):
    from quantlab.engine.api import STRATEGIES
    r, out = runner.run(STRATEGIES / name, date(2023, 1, 1), date(2024, 6, 28), tag=f"ex-{name}")
    assert r.status == "completed", r.error
    assert int(r.statistics["Fills"]) > 0


def test_expiring_flat_insight_does_not_rebalance(runner):
    """一只看多 30 天、另一只"不动" 3 天：不动的过期那天组合不重算（以前会按收盘价把持仓微调一遍，白交手续费）。"""
    code = HEAD + """
class T(QCAlgorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.qqq = self.add_equity("QQQ").symbol
        self.set_alpha(Once(lambda a: [Insight.price(self.spy, 30, InsightDirection.UP),
                                       Insight.price(self.qqq, 3, InsightDirection.FLAT)]))
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 22))
    assert r.status == "completed", r.error
    assert [x["day"] for x in rows(out, "trades.csv")] == ["2024-03-05"]               # 只有第一次买
