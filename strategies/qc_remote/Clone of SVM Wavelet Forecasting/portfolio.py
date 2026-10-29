#region imports
from AlgorithmImports import *
#endregion


class LeveragedWeightingPortfolioConstructionModel(EqualWeightingPortfolioConstructionModel):
    
    def __init__(self, rebalance = Resolution.DAILY, leverage = 20):
        super().__init__(rebalance)
        self.leverage = leverage

    def should_create_target_for_insight(self, insight):
        return insight.weight is not None

    def determine_target_percent(self, active_insights):
        result = {}

        for insight in active_insights:
            result[insight] = (insight.direction if self.respect_portfolio_bias(insight) else InsightDirection.FLAT) * insight.weight * self.leverage
        
        return result

