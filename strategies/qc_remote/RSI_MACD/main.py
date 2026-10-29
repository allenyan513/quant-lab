from AlgorithmImports import *
from datetime import datetime, timedelta
from alpha_2 import RSIMACDAlphaModel
from bounded_portfolio import BoundedAccumulativePortfolioConstructionModel

class RSIMACDAccumulationAlgorithm(QCAlgorithm):

    def initialize(self):
        self.set_start_date(2023, 1, 1)
        self.set_end_date(2025,7,1)
        self.set_cash(100000)

        self.universe_settings.resolution = Resolution.MINUTE
        # ✅ 预热所有分钟级指标
        self.set_warm_up(200, resolution=Resolution.MINUTE)   

        # 设置券商
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.CASH)

        # universe_config
        # self.set_universe_selection(universe_selection=UniverseSettings.data_normalization_mode.)

        # 目标资产：NVDA、TSLA
        # tickers = ["NVDA", "TSLA"]
        tickers = ["TSLA"]
        symbols = [ Symbol.create(ticker, SecurityType.EQUITY, Market.USA)  for ticker in tickers]
        self.add_universe_selection(ManualUniverseSelectionModel(symbols))

        self.set_benchmark("TSLA")
        # 添加 Alpha 模型
        self.add_alpha(RSIMACDAlphaModel(
            update_interval=300,
            high_rsi=75,
            low_rsi=25,
        ))

        # 投资组合模型：等权配置
        # self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
        # self.set_portfolio_construction(RSIMagnitudePortfolioConstructionModel())
        # self.set_portfolio_construction(AccumulativeInsightPortfolioConstructionModel())
        # self.set_portfolio_construction(FixedPercentPortfolioConstructionModel(percent=0.2))
        self.set_portfolio_construction(BoundedAccumulativePortfolioConstructionModel(
            step_percent=0.05, 
            min_percent=0.2, 
            max_percent=0.8, 
            initial_percent=0.5
        ))

        # 执行模型：即时执行
        self.set_execution(ImmediateExecutionModel())

        # 风控：单资产最大回撤 10%
        # self.set_risk_management(MaximumDrawdownPercentPerSecurity(0.10))
        self.set_risk_management(NullRiskManagementModel())
        # self.set_holdings()d
