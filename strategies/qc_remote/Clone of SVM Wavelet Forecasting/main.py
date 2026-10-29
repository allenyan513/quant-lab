#region imports
from AlgorithmImports import *

from alpha import SVMWaveletAlphaModel
from portfolio import LeveragedWeightingPortfolioConstructionModel
#endregion


class OptimizedUncoupledRegulators(QCAlgorithm):

    def initialize(self):
        self.set_end_date(datetime.now())
        self.set_start_date(self.end_date - timedelta(1*365))
        self.set_cash(1000000)  
        
        period = self.get_parameter("period", 152)
        leverage = self.get_parameter("leverage", 20)

        self.set_brokerage_model(BrokerageName.OANDA_BROKERAGE, AccountType.MARGIN)
        self.set_benchmark(SecurityType.FOREX, "EURUSD")

        self.universe_settings.leverage = leverage
        self.universe_settings.resolution = Resolution.MINUTE
        symbols = [ Symbol.create(pairs, SecurityType.FOREX, Market.OANDA) 
            for pairs in ["EURJPY", "GBPUSD", "AUDCAD", "NZDCHF"]]
        self.set_universe_selection(ManualUniverseSelectionModel(symbols))
        
        self.set_alpha(SVMWaveletAlphaModel(period))
        self.set_portfolio_construction(LeveragedWeightingPortfolioConstructionModel(lambda dt: None, leverage))

