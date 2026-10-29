from AlgorithmImports import *

class MultiFactorAlgorithm(QCAlgorithm):

    def initialize(self):
        self.set_start_date(2020, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100000)

        # Universe selection
        self.add_universe(self.coarse_selection)

        # Add Alpha model
        self.add_alpha(MyAlphaModel())

        # Portfolio construction model
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())

        # Execution model
        self.set_execution(ImmediateExecutionModel())

        # Risk management (可选)
        self.set_risk_management(MaximumDrawdownPercentPerSecurity(0.10))

        self.rebalance_date = None

    def coarse_selection(self, coarse):
        # 每周调仓一次
        if self.rebalance_date and self.time < self.rebalance_date:
            return Universe.Unchanged
        self.rebalance_date = self.time + timedelta(days=7)

        # 过滤掉流动性差的股票
        filtered = [x for x in coarse if x.has_fundamental_data and x.price > 5]
        sorted_by_volume = sorted(filtered, key=lambda x: x.dollar_volume, reverse=True)
        return [x.symbol for x in sorted_by_volume[:10]]


class MyAlphaModel(AlphaModel):
    def __init__(self):
        self.lookback = 90
        self.last_update = datetime.min
        self.insight_duration = timedelta(days=7)
        self.symbol_data = {}

    def update(self, algorithm: QCAlgorithm, data: Slice) -> list[Insight]:
        # 每周只更新一次
        if (algorithm.time - self.last_update).days < 7:
            return []
        self.last_update = algorithm.time

        insights = []

        for symbol, sd in self.symbol_data.items():
            # 检查是否有足够数据
            if not sd.is_ready(algorithm):
                continue

            # 计算动量（过去90天涨幅）
            momentum = sd.momentum(algorithm)
            # 计算波动率
            volatility = sd.volatility(algorithm)

            if volatility == 0:
                continue

            score = momentum / volatility
            sd.score = score

        # 排序，取前10只股票
        ranked = sorted(self.symbol_data.values(), key=lambda x: x.score, reverse=True)
        top = ranked[:10]

        for sd in top:
            insights.append(Insight.price(sd.symbol, self.insight_duration, InsightDirection.UP))

        return insights

    def on_securities_changed(self, algorithm: QCAlgorithm, changes: SecurityChanges) -> None:
        # 当证券变化时，更新 symbol_data 管理
        for security in changes.added_securities:
            self.symbol_data[security.symbol] = SymbolData(security.symbol, self.lookback)
        for security in changes.removed_securities:
            if security.symbol in self.symbol_data:
                del self.symbol_data[security.symbol]


class SymbolData:
    def __init__(self, symbol: Symbol, lookback: int):
        self.symbol = symbol
        self.lookback = lookback
        self.score = 0

    def is_ready(self, algorithm: QCAlgorithm) -> bool:
        history = algorithm.history(self.symbol, self.lookback, Resolution.DAILY)
        return not history.empty and len(history) >= self.lookback

    def momentum(self, algorithm: QCAlgorithm) -> float:
        history = algorithm.history(self.symbol, self.lookback, Resolution.DAILY)
        if history.empty:
            return 0
        prices = history['close']
        return prices.iloc[-1] / prices.iloc[0] - 1

    def volatility(self, algorithm: QCAlgorithm) -> float:
        history = algorithm.history(self.symbol, self.lookback, Resolution.DAILY)
        if history.empty:
            return 0
        returns = history['close'].pct_change().dropna()
        return returns.std()

