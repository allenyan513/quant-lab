from AlgorithmImports import *


class MovingAverageAlphaModel(AlphaModel):
    def __init__(self, fast=50, slow=200):
        self.fast = fast
        self.slow = slow
        self.symbolData = {}

    def update(self, algorithm, data):
        insights = []
        for symbol, sd in self.symbolData.items():
            if not sd.is_ready():
                continue

            # 获取当前均线状态
            if sd.fast.Current.Value > sd.slow.Current.Value:
                direction = InsightDirection.UP
            else:
                direction = InsightDirection.DOWN

            # 仅当方向变化时发出新信号
            if direction != sd.previous_direction:
                insights.append(Insight.price(symbol, timedelta(days=30), direction))
                sd.previous_direction = direction

        return insights

    def on_securities_changed(self, algorithm, changes):
        # 初始化均线指标
        for security in changes.added_securities:
            symbol = security.symbol
            self.symbolData[symbol] = SymbolData(algorithm, symbol, self.fast, self.slow)

        # 移除已删除的股票
        for security in changes.removed_securities:
            symbol = security.symbol
            if symbol in self.symbolData:
                del self.symbolData[symbol]


class SymbolData:
    def __init__(self, algorithm, symbol, fast, slow):
        self.symbol = symbol
        self.fast = algorithm.SMA(symbol, fast, Resolution.DAILY)
        self.slow = algorithm.SMA(symbol, slow, Resolution.DAILY)
        self.previous_direction = None

    def is_ready(self):
        return self.fast.is_ready and self.slow.is_ready
