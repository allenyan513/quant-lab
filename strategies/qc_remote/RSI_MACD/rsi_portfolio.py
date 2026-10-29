# region imports
from AlgorithmImports import *
# endregion

class RSIMagnitudePortfolioConstructionModel(PortfolioConstructionModel):
    def __init__(self):
        super().__init__()

    def create_targets(self, algorithm, insights):
        targets = []
        for insight in insights:
            # magnitude 表示买卖比例
            # InsightDirection.UP 表示买入，DOWN 表示卖出
            if insight.Direction == InsightDirection.UP:
                quantity = insight.magnitude  # 仓位比例，0~1
            elif insight.Direction == InsightDirection.DOWN:
                quantity = -insight.magnitude  # 负号表示卖出
            else:
                quantity = 0

            if quantity != 0:
                targets.append(PortfolioTarget.percent(algorithm, insight.Symbol, quantity))
        return targets

