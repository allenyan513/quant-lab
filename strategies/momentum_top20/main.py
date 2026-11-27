# region imports
from AlgorithmImports import *

# endregion


class MomentumTop20(QCAlgorithm):
    """Example strategy: on the first trading day of each month, before the open, pick the 20 stocks in the universe
    that rose the most over the last 12 months (skipping the most recent month) and hold them at equal weight.
    Orders fill at that day's open (fill rules in quantlab/engine/brokerage.py); stocks that drop out of the top 20
    are sold.

    This is the simplest way to write a trading strategy: one scheduled event + set_holdings. Parameters:
      top   how many stocks to pick (default 20)
    """

    def initialize(self):
        self.set_start_date(2010, 1, 1)
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.top = self.get_parameter("top", 20)
        spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.month_start(spy), self.time_rules.at(9, 0), self.rebalance)

    def rebalance(self):
        # features table: the latest month-start factors visible at this time, indexed by Symbol;
        # only stocks in the universe (about 3,000)
        f = self.features(names=["momentum_12_1"], grid="M")
        if f.empty:
            self.log("the features table has no row for this month; not rebalancing")
            return
        best = f["momentum_12_1"].dropna().nlargest(self.top)
        weight = 1 / len(best)
        targets = [PortfolioTarget(symbol, weight) for symbol in best.index]
        self.set_holdings(targets, liquidate_existing_holdings=True)
        self.log(f"Rebalance: {', '.join(s.value for s in best.index)}")
