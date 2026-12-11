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


def test_rebalance_timetable_is_the_only_trigger_when_insight_changes_are_off(runner):
    """QC's `rebalance` with settings.rebalance_portfolio_on_insight_changes = False: the weight changes every close, but
    Portfolio runs only on the first close (3/4) and then weekly (3/11, 3/18), so trades happen only at the next opens."""
    code = HEAD + """
class Drift(AlphaModel):
    def __init__(self):
        self.n = 0
    def update(self, algorithm, data):
        self.n += 1
        return [Insight.price(algorithm.symbol("SPY"), 30, InsightDirection.UP, weight=0.4 + 0.02 * self.n)]

class T(QCAlgorithm):
    def initialize(self):
        self.set_security_initializer(no_cost)
        self.add_equity("SPY")
        self.settings.rebalance_portfolio_on_insight_changes = False
        self.set_alpha(Drift())
        self.set_portfolio_construction(InsightWeightingPortfolioConstructionModel(rebalance=timedelta(days=7)))
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 22))
    assert r.status == "completed", r.error
    assert sorted({x["day"] for x in rows(out, "trades.csv")}) == ["2024-03-05", "2024-03-12", "2024-03-19"]


# -- The QC models, on a stand-in algorithm (no backtest needed) --

class _Holding:
    def __init__(self, quantity, price, average_price=0.0):
        self.quantity, self.price, self.average_price = quantity, price, average_price


class _Fundamental:
    def __init__(self, sector):
        self.asset_classification = type("A", (), {"morningstar_sector_code": sector})()


class _Algo:
    """Just what the risk and execution models read: holdings, prices, total value, fundamentals, settings, orders."""

    def __init__(self, held=None, prices=None, value=1000.0, sectors=None):
        self.held, self.prices, self.sectors, self.orders = held or {}, prices or {}, sectors or {}, []
        self.portfolio = self
        self.transactions = self
        self.total_portfolio_value = value
        from quantlab.engine.framework import AlgorithmSettings
        self.settings = AlgorithmSettings()

    def holdings(self):
        return {s: h for s, h in self.held.items() if h.quantity}

    def __getitem__(self, s):
        return self.held.get(s) or _Holding(0, self.prices.get(s, float("nan")))

    def fundamentals(self, symbols):
        return [_Fundamental(self.sectors[s]) if s in self.sectors else None for s in symbols]

    def get_open_orders(self, s):
        return []

    def market_order(self, s, q, tag=""):
        self.orders.append((s, q))


def test_trailing_stop_follows_the_peak_and_starts_over():
    from quantlab.engine.framework import TrailingStopRiskManagementModel
    m = TrailingStopRiskManagementModel(0.05)
    a = _Algo({"X": _Holding(10, 100, 100), "S": _Holding(-10, 50, 50)})
    assert m.manage_risk(a, []) == []
    a.held["X"].price, a.held["S"].price = 110, 45           # new high for the long, new low for the short
    assert m.manage_risk(a, []) == []
    a.held["X"].price = 105                                  # 4.5% below 110: kept
    assert m.manage_risk(a, []) == []
    a.held["X"].price, a.held["S"].price = 104, 47.5         # 5.5% below 110; the short 5.6% above 45
    assert sorted((t.symbol, t.quantity) for t in m.manage_risk(a, [])) == [("S", 0), ("X", 0)]
    a.held = {"X": _Holding(10, 100, 104)}                   # bought again at 104: the peak starts at the new cost
    assert m.manage_risk(a, []) == []                        # 3.8% below 104


def test_sector_cap_scales_the_whole_sector_down():
    """Cap 20% of $1000: sector 1 would hold A's target $150 plus B's $100 held = $250, so both are scaled by 0.8.
    Sector 2 ($50) and a stock with no sector are left alone; with no new targets nothing is checked."""
    from quantlab.engine.brokerage import PortfolioTarget
    from quantlab.engine.framework import MaximumSectorExposureRiskManagementModel
    m = MaximumSectorExposureRiskManagementModel(0.20)
    a = _Algo({"B": _Holding(10, 10)}, prices={"A": 10, "C": 10, "D": 10}, sectors={"A": 1, "B": 1, "C": 2})
    assert m.manage_risk(a, []) == []
    out = m.manage_risk(a, [PortfolioTarget("A", 15), PortfolioTarget("C", 5), PortfolioTarget("D", 5)])
    assert sorted((t.symbol, t.quantity) for t in out) == [("A", 12), ("B", 8)]


def test_rebalance_due_on_a_timetable():
    from datetime import datetime, timedelta

    from quantlab.engine.framework import EqualWeightingPortfolioConstructionModel as EW
    from quantlab.engine.symbol import Resolution
    t0 = datetime(2024, 3, 4, 21)
    m = EW(rebalance=timedelta(days=7))
    assert [m.rebalance_due(t0 + timedelta(days=d)) for d in (0, 1, 6, 7, 8, 14)] == [True, False, False, True, False, True]
    m = EW(rebalance=Resolution.DAILY)
    assert m.rebalance_due(t0) and m.rebalance_due(t0 + timedelta(days=1))
    m = EW(rebalance=lambda now: None)                     # a function with no next time: only the first call
    assert m.rebalance_due(t0) and not m.rebalance_due(t0 + timedelta(days=30))
    assert not EW().rebalance_due(t0)                      # no timetable: views alone decide
    with pytest.raises(TypeError):
        EW(rebalance="weekly").rebalance_due(t0)


def test_minimum_order_margin_skips_small_orders_but_not_full_sales():
    """1% of $100,000 = $1,000: a $50 top-up is skipped, a $2,000 buy goes, and selling a small position entirely goes."""
    from quantlab.engine.brokerage import PortfolioTarget
    from quantlab.engine.framework import ImmediateExecutionModel
    a = _Algo({"A": _Holding(100, 10), "B": _Holding(5, 10)}, prices={"C": 10}, value=100_000.0)
    targets = [PortfolioTarget("A", 105), PortfolioTarget("B", 0), PortfolioTarget("C", 200)]
    ImmediateExecutionModel().execute(a, targets)
    assert sorted(a.orders) == [("A", 5), ("B", -5), ("C", 200)]           # 0 (the default) skips nothing
    a.orders.clear()
    a.settings.minimum_order_margin_portfolio_percentage = 0.01
    ImmediateExecutionModel().execute(a, targets)
    assert sorted(a.orders) == [("B", -5), ("C", 200)]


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
