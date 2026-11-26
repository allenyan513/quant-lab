# region imports
from AlgorithmImports import *

# endregion


class MomentumFrameworkAlpha(AlphaModel):
    """1. 选股：每月第一个交易日收盘，挑动量（过去 12 个月、去掉最近 1 个月）最强的 top 只，看多；
    上个月挑了、这个月没挑的，看法改成"不动"（组合模型会把它卖掉）。

    改这里换成你的信号：因子库 algorithm.features、自己的数据 algorithm.mine（data/mine/ 里的表）、
    价格历史 algorithm.history。只看得到当时已经知道的数据，不用担心偷看未来。"""

    def __init__(self, top: int = 20):
        self.top = top
        self.month = None
        self.held: set = set()

    def update(self, algorithm, data):
        if algorithm.time.month == self.month:
            return []                                  # 一个月只出一次看法
        self.month = algorithm.time.month
        f = algorithm.features(names=["momentum_12_1"], grid="M")
        if f.empty:
            return []
        best = set(f["momentum_12_1"].dropna().nlargest(self.top).index)
        insights = [Insight.price(s, timedelta(days=40), InsightDirection.UP) for s in best]
        insights += [Insight.price(s, timedelta(days=40), InsightDirection.FLAT) for s in self.held - best]
        self.held = best
        return insights


class MomentumFramework(QCAlgorithm):
    """动量前 20（四步框架示例）：和 momentum_top20 同一个想法，照 QC 的四步框架写：每个部件单独能换

    照 QuantConnect 的四步框架写（quantlab/engine/framework.py），每一步一个部件，换你想研究的那一块就行：
      1. 选股  MomentumFrameworkAlpha（上面）                  出看法：看多哪些、多久有效
      2. 组合  EqualWeightingPortfolioConstructionModel   看法变成目标仓位：等权
      3. 风控  MaximumSecurityWeight、MaximumDrawdownPercentPerSecurity   单只不超过 max_weight、单只亏 25% 卖掉
      4. 执行  ImmediateExecutionModel              目标一次调到位（下单后第一个开盘按开盘价成交）
    框架每天收盘跑一遍。现成的部件还有：InsightWeighting / ConfidenceWeighting（按看法的 weight、confidence 分仓）、
    MaximumDrawdownPercentPortfolio（整体回撤清仓）、MaximumUnrealizedProfitPercentPerSecurity（止盈）……
    写自己的就继承 AlphaModel、PortfolioConstructionModel、RiskManagementModel、ExecutionModel。

    跑：uv run ql backtest <名字> --start 2015-01-01
    参数（config.json 里有默认值，命令行 --param top=30 改）：top 挑几只，max_weight 单只上限。
    """

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.add_equity("SPY")
        top = self.get_parameter("top", 20)
        max_weight = self.get_parameter("max_weight", 0.1)
        self.set_alpha(MomentumFrameworkAlpha(top))                                         # 1. 选股
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())  # 2. 组合
        self.add_risk_management(MaximumSecurityWeight(max_weight))              # 3. 风控
        self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.25))
        self.set_execution(ImmediateExecutionModel())                            # 4. 执行
