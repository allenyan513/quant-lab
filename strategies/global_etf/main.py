# region imports
from AlgorithmImports import *

# endregion

REBALANCE_MONTHS = (1, 7)          # every 6 months


class GlobalEtf(QCAlgorithm):
    """Four ETFs at fixed weights: 70% stocks / 30% bonds, each of them 70% US / 30% abroad (issue #411).

    Bought on the first trading day of a month, then set back to the weights every January and July. Dividends wait in cash
    until then. research.ipynb says why these ETFs and these numbers, and that the mix does not beat SPY.

    Parameters (defaults in config.json): us_bonds, intl_stocks, intl_bonds, the ETF in each of those places.
    """

    def initialize(self):
        self.set_start_date(2008, 1, 2)          # EMB, the youngest of the four, starts in December 2007
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        weights = {
            "SPY": 0.49,                                       # US stocks        70% x 70%
            self.get_parameter("us_bonds", "IEF"): 0.21,       # US Treasuries    70% x 30%
            self.get_parameter("intl_stocks", "VEU"): 0.21,    # stocks abroad    30% x 70%
            self.get_parameter("intl_bonds", "EMB"): 0.09,     # bonds abroad     30% x 30%
        }
        self.weights = {self.add_equity(ticker).symbol: weight for ticker, weight in weights.items()}
        self.schedule.on(self.date_rules.month_start("SPY"), self.time_rules.at(9, 0), self.rebalance)

    def rebalance(self):
        """The first trading day of each month at 09:00; the orders fill at that day's open."""
        if self.portfolio.invested and self.time.month not in REBALANCE_MONTHS:
            return
        missing = [s.value for s in self.weights if not self.securities[s].price > 0]
        if missing:                              # the engine would buy the others and say nothing
            raise ValueError(f"No price for {', '.join(missing)} on {self.time:%Y-%m-%d}: run `uv run ql data pull`")
        self.set_holdings([PortfolioTarget(symbol, weight) for symbol, weight in self.weights.items()])
