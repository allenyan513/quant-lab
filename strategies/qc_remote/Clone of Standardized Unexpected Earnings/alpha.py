#region imports
from AlgorithmImports import *
#endregion


class MonthlyLongAlphaModel(AlphaModel):
    
    _securities = []
    _month = -1

    def update(self, algorithm: QCAlgorithm, data: Slice) -> List[Insight]:
        # Rebalance monthly when there is quote data, not when we get corporate action
        if data.time.month == self._month or data.quote_bars.count == 0:
            return []

        if not self._securities:
            algorithm.log('MonthlyLongAlphaModel.update: securities collection is empty')
            return []

        self._month = data.time.month

        # Emit insights
        return [Insight.price(security.symbol, Expiry.EndOfMonth, InsightDirection.UP) 
            for security in self._securities if security.symbol in data.quote_bars and security.price]

    def on_securities_changed(self, algorithm: QCAlgorithm, changes: SecurityChanges) -> None:
        for security in changes.added_securities:            
            self._securities.append(security)

        for security in changes.removed_securities:
            if security in self._securities:
                self._securities.remove(security)

