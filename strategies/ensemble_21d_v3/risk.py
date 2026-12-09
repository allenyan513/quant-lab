"""Step 3 of ensemble_21d_v3, risk: the drawdown cut (research_05_risk.ipynb in ensemble_21d_v2, rule R6)."""


class DrawdownCut:
    """Sell everything once the equity is `limit` (0.15) below its highest close, stay out `out_days` trading days (21),
    then go back in and count the highest close again from there. The portfolio (InverseVolWeighting) asks it at every
    close what share of the equity to invest: 1.0, or 0.0 while out.

    Why this rule and no other: 78% of the strategy's daily moves go with the market, so its drawdowns are the market's.
    Stops on single stocks sold low and missed the rebounds; a sector cap, a volatility target and a SPY trend filter
    cost more than they saved. This one lowered the max drawdown in both research periods (2020-2025: -39% to -23%;
    2012-2019: -21% to -16%) at an equal or better Sharpe ratio, on only four triggers in 14 years.
    QC's MaximumDrawdownPercentPortfolio(is_trailing=True) is the same idea but buys back at once."""

    def __init__(self, limit: float = 0.15, out_days: int = 21):
        self.limit, self.out_days = limit, out_days
        self.peak = None
        self.waiting = 0                                     # trading days left out of the market

    def level(self, algorithm) -> float:
        equity = algorithm.portfolio.total_portfolio_value
        if self.waiting:
            self.waiting -= 1
            if not self.waiting:
                self.peak = equity                           # back in: count from here
            return 0.0 if self.waiting else 1.0
        self.peak = max(self.peak or equity, equity)
        if equity / self.peak - 1 <= -self.limit:
            self.waiting = self.out_days
            return 0.0
        return 1.0
