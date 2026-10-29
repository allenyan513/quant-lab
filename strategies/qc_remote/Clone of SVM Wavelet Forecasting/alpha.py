#region imports
from AlgorithmImports import *

from SVMWavelet import SVMWavelet
#endregion
        

class SVMWaveletAlphaModel(AlphaModel):
    
    def __init__(self, period):
        self._period = period
        self._wavelet = SVMWavelet()
        self._symbol_data = {}
        self._day = -1
        
    def update(self, algorithm, data):
        insights = []

        if self._day == algorithm.time.day: 
            return []
        self._day = algorithm.time.day
        
        for symbol, data in self._symbol_data.items():
            if not algorithm.is_market_open(symbol):
                continue

            prices = data.prices()
            forecasted_value = self._wavelet.forecast(prices)
            
            # if the sums of the weights > 1, IWPCM normalizes the sum to 1, which
            #   means we don't need to worry about normalizing them
            weight = (forecasted_value / prices[-1]) - 1
            
            if weight > 0.005:
                insights.append(Insight.price(symbol, timedelta(1), InsightDirection.UP, weight=abs(weight)))
            elif weight < -0.005:
                insights.append(Insight.price(symbol, timedelta(1), InsightDirection.DOWN, weight=abs(weight)))
            
            algorithm.insights.cancel([symbol])
        
        return insights
  
    def on_securities_changed(self, algorithm, changed):
        for security in changed.added_securities:
            symbol = security.symbol
            self._symbol_data[symbol] = SymbolData(algorithm, symbol, self._period)
        
        for security in changed.removed_securities:
            data = self._symbol_data.pop(security.symbol, None)
            if data:
                data.dispose()


class SymbolData:
    def __init__(self, algorithm, symbol, period):
        self._algorithm = algorithm
        self._symbol = symbol
        self._close = RollingWindow[float](period)

        self._consolidator = QuoteBarConsolidator(timedelta(1))
        self._consolidator.data_consolidated += self._on_consolidated
        algorithm.subscription_manager.add_consolidator(symbol, self._consolidator)

        hist = algorithm.history[QuoteBar](symbol, period, Resolution.DAILY)
        for bar in hist:
            self._consolidator.update(bar)
    
    def _on_consolidated(self, sender, bar):
        self._close.add(bar.close)

    def dispose(self):
        self._close.reset()
        self._algorithm.subscription_manager.remove_consolidator(self._symbol, self._consolidator)

    def prices(self):
        return np.array(list(self._close))[::-1]

