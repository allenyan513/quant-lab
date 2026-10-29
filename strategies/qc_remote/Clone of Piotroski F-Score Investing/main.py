# region imports
from AlgorithmImports import *
from security_initializer import CustomSecurityInitializer
from universe import FScoreUniverseSelectionModel
# endregion

class PiotroskiFScoreInvesting(QCAlgorithm):

    def initialize(self):
        self.set_end_date(datetime.now())
        self.set_start_date(self.end_date - timedelta(1*365))
        self.set_cash(10000000)  # Set Strategy Cash

        ### Parameters ###
        # The Piotroski F-Score threshold we would like to invest into stocks with F-Score >= of that
        fscore_threshold = self.get_parameter("fscore_threshold", 7)

        ### Reality Modeling ###
        # Interactive Broker Brokerage fees and margin
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        # Custom security initializer
        self.set_security_initializer(CustomSecurityInitializer(self))

        ### Universe Settings ###
        self.universe_settings.resolution = Resolution.DAILY

        # Our universe is selected by Piotroski's F-Score
        self.add_universe_selection(FScoreUniverseSelectionModel(fscore_threshold))
        # Assume we want to just buy and hold the selected stocks, rebalance daily
        self.add_alpha(ConstantAlphaModel(InsightType.PRICE, InsightDirection.UP, timedelta(1)))
        # Avoid overconcentration of risk in related stocks in the same sector, we invest the same size in every sector
        self.set_portfolio_construction(SectorWeightingPortfolioConstructionModel())
        # Avoid placing orders with big bid-ask spread to reduce friction cost
        self.set_execution(SpreadExecutionModel(0.01))       # maximum 1% spread allowed
        # Assume we do not have any risk management measures
        self.add_risk_management(NullRiskManagementModel())

    def on_securities_changed(self, changes):
        # Log the universe changes to test the universe selection model
        # In this case, the added security should be the same as the logged stocks with F-score >= 7
        # if self.live_mode:
        #     self.log(changes)
        self.log(changes)

