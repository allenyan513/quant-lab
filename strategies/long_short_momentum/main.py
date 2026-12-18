from quantlab.strategy import *


class LongShortMomentum(Algorithm):
    """Example long-short strategy: on the first trading day of each month, before the open, rank the largest stocks
    (`pool`, by market cap) by 12-1 month momentum; buy the `top` strongest for `long_weight` of the equity in all and sell
    short the `top` weakest for `short_weight`, each side at equal weight. Stocks that leave either list are closed out.

    Shorting needs a margin account (the default cash account rejects a short). A short pays a borrow fee each night
    (0.5% a year by default; set_borrow_rate per stock), and the account must stay above its maintenance margin or a margin
    call sells at the next open (docs/how-it-works/5-engine.md, "The account"). Parameters:
      top           stocks on each side (default 20)
      pool          how many of the largest stocks to rank (default 500)
      long_weight   the long side as a share of equity (default 1.0)
      short_weight  the short side as a share of equity (default 0.5; 0 runs the same picks long only)
    """

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        self.top = int(self.get_parameter("top", 20))
        self.pool = int(self.get_parameter("pool", 500))
        self.long_weight = float(self.get_parameter("long_weight", 1.0))
        self.short_weight = float(self.get_parameter("short_weight", 0.5))
        spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.month_start(spy), self.time_rules.at(9, 0), self.rebalance)

    def rebalance(self):
        # the latest month-start features visible now, one row per stock in the universe (about 3,000), indexed by Symbol
        f = self.features(names=["momentum_12_1", "log_cap"], grid="M").dropna()
        if len(f) < 2 * self.top:
            self.log(f"only {len(f)} stocks have features this month; not rebalancing")
            return
        momentum = f.nlargest(self.pool, "log_cap")["momentum_12_1"]
        winners, losers = momentum.nlargest(self.top), momentum.nsmallest(self.top)
        targets = [PortfolioTarget(s, self.long_weight / self.top) for s in winners.index]
        if self.short_weight > 0:
            targets += [PortfolioTarget(s, -self.short_weight / self.top) for s in losers.index]
        self.set_holdings(targets, liquidate_existing_holdings=True)

    def on_margin_call_warning(self):
        self.log("Margin call warning: less than 5% of equity above the maintenance margin")

    def on_margin_call(self, requests):
        self.log("Margin call: " + ", ".join(f"{r.quantity:+g} {r.symbol.value}" for r in requests))
        return requests
