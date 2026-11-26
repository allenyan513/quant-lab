# region imports
from AlgorithmImports import *

# endregion


class MomentumTop20(QCAlgorithm):
    """示例策略：每月第一个交易日开盘前，在股票池里挑过去 12 个月（去掉最近 1 个月）涨得最多的 20 只，等权持有。
    下的单当天开盘成交（成交规则见 quantlab/engine/brokerage.py），掉出前 20 的卖掉。

    这是给队员看的最简单的交易写法：一个定时事件 + set_holdings。参数：
      top   挑几只（默认 20）
    """

    def initialize(self):
        self.set_start_date(2010, 1, 1)
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.top = self.get_parameter("top", 20)
        spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.month_start(spy), self.time_rules.at(9, 0), self.rebalance)

    def rebalance(self):
        # 因子表：当时能看到的最新一个月初的因子，行索引是 Symbol，只有股票池里的（大约 3,000 只）
        f = self.features(names=["momentum_12_1"], grid="M")
        if f.empty:
            self.log("因子表里没有这个月，不调仓")
            return
        best = f["momentum_12_1"].dropna().nlargest(self.top)
        weight = 1 / len(best)
        targets = [PortfolioTarget(symbol, weight) for symbol in best.index]
        self.set_holdings(targets, liquidate_existing_holdings=True)
        self.log(f"调仓：{', '.join(s.value for s in best.index)}")
