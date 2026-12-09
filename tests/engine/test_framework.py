"""Four-step framework (quantlab/engine/framework.py): insights -> target positions -> risk -> orders, run once at each close, filled at the next open."""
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
    \"\"\"Issues the given insights the first time it is called, nothing afterwards.\"\"\"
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
    """Bullish on SPY for 5 days: insight issued at the 3/4 close -> at the 3/5 open buys 99.75% of total assets; the insight expires 3/9 (Saturday) at 16:00,
    at the next close (3/11) the framework sees the expiry -> sells at the 3/12 open."""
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
    """Two bullish: half each; then one of them turns "flat": it is sold, and the other goes to the full amount."""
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
        self.log(f"SPY weight {self.portfolio['SPY'].holdings_value / v:.2f}, QQQ {self.portfolio['QQQ'].quantity:g} shares")
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 12))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    first = [x for x in t if x["day"] == "2024-03-05"]
    assert {x["symbol"] for x in first} == {"SPY", "QQQ"}
    assert "QQQ 0 shares" in out.log() and ("SPY weight 0.99" in out.log() or "SPY weight 1.00" in out.log())


def test_risk_models_cut_losers_and_cap_weights(runner):
    """A single stock losing a little (threshold set to 0.01%) is sold: MaximumDrawdownPercentPerSecurity; a single target is at most 30%: MaximumSecurityWeight."""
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
    assert 0.25 < float(first["holdings"]) / float(first["equity"]) <= 0.3            # capped at 30%, not all of it
    assert len(t) >= 2 and float(t[1]["quantity"]) < 0                                 # sold after a small fall


def test_emit_insights_and_securities_changed(runner):
    """Without an Alpha model, call emit_insights directly in the algorithm; a changed universe notifies the Alpha's on_securities_changed."""
    code = HEAD + """
class Watch(AlphaModel):
    def on_securities_changed(self, algorithm, changes):
        algorithm.log(f"pool gained {len(changes.added_securities)} stocks")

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
    assert "pool gained 3 stocks" in out.log()
    t = rows(out, "trades.csv")
    assert len(t) == 2 and {x["day"] for x in t} == {"2024-03-06"}                    # 3/5 close issues the target -> 3/6 open


def test_portfolio_target_percent_is_shares_and_insight_weighting(runner):
    code = HEAD + """
class T(QCAlgorithm):
    def initialize(self):
        self.set_security_initializer(no_cost)
        self.spy = self.add_equity("SPY").symbol
        self.qqq = self.add_equity("QQQ").symbol
        t = PortfolioTarget.percent(self, self.spy, 0.5)
        self.log(f"half is {t.quantity:g} shares, price {self.portfolio[self.spy].price:.2f}")
        self.set_alpha(Once(lambda a: [Insight.price(self.spy, 30, InsightDirection.UP, weight=0.9),
                                       Insight.price(self.qqq, 30, InsightDirection.UP, weight=0.9)]))
        self.set_portfolio_construction(InsightWeightingPortfolioConstructionModel())
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 8))
    assert r.status == "completed", r.error
    import re
    m = re.search(r"half is (\d+) shares, price ([\d.]+)", out.log())
    assert int(m.group(1)) == math.trunc(100_000 * 0.9975 * 0.5 / float(m.group(2)))
    eq = rows(out, "equity.csv")
    last = eq[-1]
    assert 0.95 < float(last["holdings"]) / float(last["equity"]) <= 1.0              # 0.9 + 0.9 > 1: scaled to 100% in total


def test_framework_is_quiet_when_unused(runner):
    """An algorithm without the framework behaves as before: with no on_data there is no extra close event, and it places no orders."""
    code = """
class Q(QCAlgorithm):
    def initialize(self):
        self.add_equity("SPY")
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 6))
    assert r.status == "completed" and not (out.run_dir / "trades.csv").exists()


@pytest.mark.parametrize("name", ["momentum_framework", "momentum_top20"])
@pytest.mark.slow
def test_example_strategies_run(runner, name):
    from quantlab.engine.api import STRATEGIES
    r, _out = runner.run(STRATEGIES / name, date(2023, 1, 1), date(2024, 6, 28), tag=f"ex-{name}")
    assert r.status == "completed", r.error
    assert int(r.statistics["Fills"]) > 0


def test_expiring_flat_insight_does_not_rebalance(runner):
    """One stock bullish for 30 days, another "flat" for 3 days: the portfolio is not recomputed on the day the flat one expires (before, holdings were rebalanced at the close price, wasting fees)."""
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
    assert [x["day"] for x in rows(out, "trades.csv")] == ["2024-03-05"]               # only the first buy


def test_top_rank_holds_the_best_scores_and_rebalances_every_nth_batch(runner):
    """TopRankPortfolioConstructionModel (long_12m, short_7d): every close a new batch scores all four (all UP, so the views' signature never
    changes: only every_close makes it rebalance). Top 2, every 3rd batch: batch 1 (3/4 close) buys SPY and QQQ at the 3/5 open; batches 2 and 3
    already rank IWM and RSP first but change nothing; batch 4 (3/7 close) swaps to IWM and RSP at the 3/8 open."""
    code = HEAD + """
class Scores(AlphaModel):
    def __init__(self):
        self.n = 0
    def update(self, algorithm, data):
        self.n += 1
        score = {"SPY": 3, "QQQ": 2, "IWM": 1, "RSP": 0} if self.n == 1 else {"SPY": 0, "QQQ": 1, "IWM": 3, "RSP": 2}
        return [Insight.price(algorithm.symbol(t), 30, InsightDirection.UP, magnitude=v) for t, v in score.items()]

class T(QCAlgorithm):
    def initialize(self):
        self.set_security_initializer(no_cost)
        for t in ("SPY", "QQQ", "IWM", "RSP"):
            self.add_equity(t)
        self.set_alpha(Scores())
        self.set_portfolio_construction(TopRankPortfolioConstructionModel(top=2, every=3))
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 11))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    assert sorted({x["day"] for x in t}) == ["2024-03-05", "2024-03-08"]
    assert {x["symbol"] for x in t if x["day"] == "2024-03-05"} == {"SPY", "QQQ"}
    swap = {x["symbol"]: float(x["quantity"]) > 0 for x in t if x["day"] == "2024-03-08"}
    assert swap == {"SPY": False, "QQQ": False, "IWM": True, "RSP": True}


def test_security_initializer_reaches_stocks_never_added(runner, store):
    """Guards a past mistake (2026-12-09): a framework strategy trading a stock it never added got the default 5 bps and
    IB fees, whatever its security initializer said. Here QQQ is traded without add_equity: the initializer's 1% slippage
    and zero fee apply. SPY is added, then removed while held, then sold: its zero fee still applies."""
    code = HEAD + """
def costly(s):
    s.set_fee_model(ConstantFeeModel(0))
    s.set_slippage_model(ConstantSlippageModel(0.01))

class T(QCAlgorithm):
    def initialize(self):
        self.set_security_initializer(costly)
        self.spy = self.add_equity("SPY").symbol
        self.set_alpha(Once(lambda a: [Insight.price(a.symbol("QQQ"), 30, InsightDirection.UP, weight=0.4),
                                       Insight.price(self.spy, 30, InsightDirection.UP, weight=0.4)]))
        self.set_portfolio_construction(InsightWeightingPortfolioConstructionModel())
        self.schedule.on(self.date_rules.on(2024, 3, 7), self.time_rules.at(12, 0), self.drop)
    def drop(self):
        self.remove_security(self.spy)
        self.liquidate(self.spy)
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 8))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    assert {x["symbol"] for x in t} == {"SPY", "QQQ"} and all(float(x["fee"]) == 0 for x in t)
    qqq = next(x for x in t if x["symbol"] == "QQQ")
    raw = DataPortal(store).at(date(2024, 3, 6)).prices([K.QQQ], ("open",), bars=1, adjust="raw")["open"].iloc[0]
    assert float(qqq["price"]) == pytest.approx(raw * 1.01)
