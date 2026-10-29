from AlgorithmImports import *

class BoundedAccumulativePortfolioConstructionModel(PortfolioConstructionModel):
    def __init__(self, step_percent=0.1, min_percent=0.2, max_percent=0.8, initial_percent=0.5):
        super().__init__()
        self.step_percent = step_percent   # 每次调整 ±10%
        self.min_percent = min_percent     # 最低持仓比例
        self.max_percent = max_percent     # 最高持仓比例
        self.initial_percent = initial_percent
        self.current_weights = {}          # 记录当前目标权重


    def create_targets(self, algorithm, insights):
        targets = []

        for insight in insights:
            symbol = insight.Symbol
            direction = insight.Direction
            magnitude = insight.magnitude

            # 获取当前仓位
            current_percent = self.current_weights.get(symbol, 0.0)

            # 如果当前仓位为0，表示未初始化，则直接建仓 initial_percent
            if current_percent == 0.0:
                new_percent = self.initial_percent
                targets.append(PortfolioTarget.percent(algorithm, symbol, new_percent))
                algorithm.Debug(f"{symbol.Value}: 初始化持仓 {new_percent*100:.1f}%")
                continue  # 初始化后本次不再做 UP/DOWN 调整


            # 根据信号调整
            if direction == InsightDirection.UP:
                new_percent = current_percent + self.step_percent
            elif direction == InsightDirection.DOWN:
                new_percent = current_percent - self.step_percent
            else:
                new_percent = current_percent

            # # 限制范围
            # if new_percent < self.min_percent or new_percent > self.max_percent:
            #     algorithm.Debug(f"{symbol.Value}: Skipped (in {self.min_percent*100:.0f}%~{self.max_percent*100:.0f}%)")
            #     continue

            # 更新并创建目标
            new_percent = max(self.min_percent, min(self.max_percent, new_percent))
            self.current_weights[symbol] = new_percent
            targets.append(PortfolioTarget.percent(algorithm, symbol, new_percent))
            algorithm.Debug(f"{symbol.Value}: {direction} → target {new_percent*100:.1f}%")

        return targets

