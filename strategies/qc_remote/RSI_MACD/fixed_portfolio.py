# region imports
from AlgorithmImports import *
# endregion

# Your New Python File

class FixedPercentPortfolioConstructionModel(PortfolioConstructionModel):
    def __init__(self, percent=0.1):
        super().__init__()
        self.percent = percent

    def create_targets(self, algorithm, insights):
        targets = []
        for insight in insights:
            direction = insight.Direction
            if direction == InsightDirection.UP:
                targets.append(PortfolioTarget.percent(algorithm, insight.symbol, self.percent))
            elif direction == InsightDirection.DOWN:
                targets.append(PortfolioTarget.percent(algorithm, insight.symbol, -self.percent))
        return targets
