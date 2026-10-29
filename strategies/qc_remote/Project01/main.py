# QUANTCONNECT.COM - Democratizing Finance, Empowering Individuals.
# Lean Algorithmic Trading Engine v2.0. Copyright 2014 QuantConnect Corporation.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from AlgorithmImports import *
from ma_alpha import MovingAverageAlphaModel
from custom_universe import CustomUniverseSelectionModel


class BasicTemplateFrameworkAlgorithm(QCAlgorithm):
    def initialize(self):
        # Set requested data resolution
        self.universe_settings.resolution = Resolution.DAILY
        self.set_end_date(datetime.now())
        self.set_start_date(self.end_date - timedelta(5*365))
        self.set_cash(100000)           #Set Strategy Cash
        symbols = [
            Symbol.create("SPY", SecurityType.EQUITY, Market.USA),
            Symbol.create("TSLA",SecurityType.EQUITY, Market.USA),
            Symbol.create("AAPL", SecurityType.EQUITY, Market.USA),
            Symbol.create("FB", SecurityType.EQUITY, Market.USA),
            Symbol.create("GOOG", SecurityType.EQUITY, Market.USA),
        ]
        # self.set_universe_selection(ManualUniverseSelectionModel(symbols))
        self.set_universe_selection(CustomUniverseSelectionModel(
            self,
            self.universe_settings,
            coarse_size=500,
            fine_size=5
        ))
        # self.set_alpha(ConstantAlphaModel(InsightType.PRICE, InsightDirection.UP, timedelta(minutes = 20), 0.025, None))
        self.set_alpha(MovingAverageAlphaModel())
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel(Resolution.DAILY))
        self.set_execution(ImmediateExecutionModel())
        self.set_risk_management(MaximumDrawdownPercentPerSecurity(0.01))

        self.set_warm_up(timedelta(200))
        self.debug("Algorithm Initialized")

    def on_order_event(self, order_event):
        if order_event.status == OrderStatus.FILLED:
            self.debug("Purchased Stock: {0}".format(order_event.symbol))

