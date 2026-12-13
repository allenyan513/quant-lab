# region imports
from AlgorithmImports import *

# endregion


class MomentumFrameworkAlpha(AlphaModel):
    """Step 1, alpha: on the first trading day of each month, pick the `top` stocks with the strongest momentum
    (the last 12 months, skipping the most recent month) and emit an UP insight for each. Stocks picked last month
    but not this month get a FLAT insight, so portfolio construction sells them. Each insight's tag says why
    (e.g. "momentum_12_1 rank 3/480, score 0.4123: in top 20"), so the daily insights file explains every signal.

    Replace this with your own signal. You can read the factor library (algorithm.features), your own data
    (algorithm.mine, the tables in data/mine/) and price history (algorithm.history). You only ever see data
    that was known at that point in time, so you cannot peek into the future by accident."""

    def __init__(self, top: int = 20):
        self.top = top
        self.month = None
        self.held: set = set()

    def update(self, algorithm, data):
        if algorithm.time.month == self.month:
            return []                                  # emit insights once a month
        self.month = algorithm.time.month
        f = algorithm.features(names=["momentum_12_1"], grid="M")
        if f.empty:
            return []
        scores = f["momentum_12_1"].dropna()
        best = set(scores.nlargest(self.top).index)
        rank = scores.rank(ascending=False, method="first")      # 1 = strongest; only for the note, the pick above decides

        def why(s, verdict):
            """The reason, written in the insight's tag (and so in insights/<date>.json): the rule, the rank and the score."""
            if s not in rank.index:
                return f"momentum_12_1: no score this month, {verdict}"
            return f"momentum_12_1 rank {int(rank[s])}/{len(scores)}, score {scores[s]:.4f}: {verdict}"

        insights = [Insight.price(s, timedelta(days=40), InsightDirection.UP, tag=why(s, f"in top {self.top}"))
                    for s in best]
        insights += [Insight.price(s, timedelta(days=40), InsightDirection.FLAT, tag=why(s, f"out of top {self.top}"))
                     for s in self.held - best]
        self.held = best
        return insights


class MomentumFramework(QCAlgorithm):
    """Momentum top 20 (framework example): the same idea as momentum_top20,
    with each step as a component you can swap on its own.

    Written in QuantConnect's four-step framework (quantlab/engine/framework.py). Each step is one component,
    so you only swap the piece you want to study:
      1. Alpha                    MomentumFrameworkAlpha (above)
                                  emits insights: which stocks to be long, and for how long
      2. Portfolio construction   EqualWeightingPortfolioConstructionModel
                                  turns insights into target weights: equal weight
      3. Risk management          MaximumSecurityWeight, MaximumDrawdownPercentPerSecurity
                                  caps each stock at max_weight; sells a stock that is down 25%
      4. Execution                ImmediateExecutionModel
                                  trades to the targets at once (orders fill at the next open)
    The framework runs once a day after the close. Other ready-made components: InsightWeighting /
    ConfidenceWeighting (size by the insight's weight or confidence), MaximumDrawdownPercentPortfolio
    (sell everything on a portfolio drawdown), MaximumUnrealizedProfitPercentPerSecurity (take profit), ...
    To write your own, subclass AlphaModel, PortfolioConstructionModel, RiskManagementModel or ExecutionModel.

    Run it:  uv run ql backtest momentum_framework
    Parameters (defaults in config.json; override on the command line with --param top=30):
      top          how many stocks to pick
      max_weight   the largest weight one stock may have
    """

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.add_equity("SPY")
        top = self.get_parameter("top", 20)
        max_weight = self.get_parameter("max_weight", 0.1)
        self.set_alpha(MomentumFrameworkAlpha(top))                                         # 1. alpha
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())  # 2. portfolio construction
        self.add_risk_management(MaximumSecurityWeight(max_weight))              # 3. risk management
        self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.25))
        self.set_execution(ImmediateExecutionModel())                            # 4. execution
