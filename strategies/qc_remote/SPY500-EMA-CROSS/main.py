# region imports
from AlgorithmImports import *
# endregion

class FrameworkAlphaModelAlgorithm(QCAlgorithm):
    def initialize(self) -> None:
        self.set_start_date(2020, 9, 1)
        self.set_end_date(2025, 10, 10)
        # Seed the price of each asset with its last known price to avoid trading errors.
        self.set_security_initializer(
            BrokerageModelSecurityInitializer(
                self.brokerage_model, 
                FuncSecuritySeeder(self.get_last_known_prices)
            )
        )
        # Add a universe of liquid equities since they have capital to support demand and trends.
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe_selection(ETFConstituentsUniverseSelectionModel("SPY"))
        # Using an EMA cross-alpha model to trade on medium versus long-term trends.
        self.add_alpha(EmaCrossAlphaModel(60, 200, Resolution.DAILY))
        # Equally invested in insights to dissipate capital risk evenly.
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
