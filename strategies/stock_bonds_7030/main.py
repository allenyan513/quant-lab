# region imports
from AlgorithmImports import *

# endregion


class StockBonds(QCAlgorithm):
    """70% US stocks (SPY), 30% US Treasury bonds (IEF), set back to 70/30 twice a year.

    Bought on the first day, then rebalanced on the first trading day of every January and July.
    """

    def initialize(self):
        self.set_start_date(2008, 1, 2)                # no end date: the backtest runs to the last day of data
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.stocks = self.add_equity("SPY").symbol
        self.bonds = self.add_equity(self.get_parameter("bonds", "IEF")).symbol
        self.half_year = None                          # the half-year of the last rebalance
        self.schedule.on(self.date_rules.every_day("SPY"), self.time_rules.at(9, 0), self.rebalance)

    def rebalance(self):
        """Every trading day at 09:00, but it trades only once per half-year; the orders fill at that day's open."""
        half_year = (self.time.year, self.time.month > 6)
        if half_year == self.half_year:
            return
        for symbol in (self.stocks, self.bonds):
            if not self.securities[symbol].price > 0:  # the engine would skip it and say nothing
                raise ValueError(f"No price for {symbol.value} on {self.time:%Y-%m-%d}: run `uv run ql data pull`")
        self.set_holdings([PortfolioTarget(self.stocks, 0.7), PortfolioTarget(self.bonds, 0.3)])
        self.half_year = half_year
