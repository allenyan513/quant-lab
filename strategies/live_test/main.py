from quantlab.strategy import *


class LiveTest(Algorithm):
    """A strategy for testing live trading, not for making money (2026-12-21): it trades every day and never holds many
    stocks, so a node, its container and the broker get orders daily and a day is easy to check by hand.

    Every trading day, before the open, it looks at the `pool` largest stocks (by market cap) and holds the `top` of them
    with the lowest 5-day RSI (the most sold-off this week), equal weight. The most sold-off names change almost every
    day, so most days sell one or two and buy one or two; a day has at most 2 x `top` orders. Large stocks only, so the
    orders fill at the open like anyone's would.

    It needs no model and no training: two columns of the features table (rsi_5, log_cap). Daily turnover this high costs
    more in fees and slippage than the signal earns; the backtest says how much.

    Run it:       uv run ql backtest live_test                      (from 2026-01-01)
    Trade it:     uv run ql live start live_test                    (simulated money)
                  uv run ql live start live_test --broker ibkr      (your IBKR paper account)

    Parameters (config.json; override with --param top=3):
      top    how many stocks to hold; default 5
      pool   how many of the largest stocks to choose from; default 100
    """

    PERIOD = timedelta(days=3)

    def initialize(self):
        self.set_start_date(2026, 1, 1)
        self.set_cash(1_000_000)
        self._pool = int(self.get_parameter("pool", 100))
        spy = self.add_equity("SPY", Resolution.DAILY).symbol
        self.schedule.on(self.date_rules.every_day(spy), self.time_rules.at(9, 0), self.rank)
        self.set_portfolio_construction(TopRankPortfolioConstructionModel(int(self.get_parameter("top", 5)), 1))
        self.set_execution(ImmediateExecutionModel())

    def rank(self):
        as_of = self.time.date()
        x = self.features(names=["rsi_5", "log_cap"], grid="D")          # indexed by Symbol; only stocks in the universe
        if x.empty or x["date"].iloc[0].date() != as_of:
            self.error(f"{as_of}: the features table has no row for this day; no orders today")
            return
        large = x.dropna(subset=["rsi_5", "log_cap"]).nlargest(self._pool, "log_cap")
        # magnitude = how sold-off: the portfolio model holds the `top` largest magnitudes
        self.emit_insights([Insight.price(s, self.PERIOD, InsightDirection.UP, magnitude=float(100 - v))
                            for s, v in large["rsi_5"].items()])
        self.log(f"{as_of}: {len(large)} large stocks ranked by 5-day RSI")
