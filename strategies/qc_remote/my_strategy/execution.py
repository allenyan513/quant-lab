# region imports
from AlgorithmImports import *
# endregion

# 5. 执行（Execution）：把目标变成订单。
#
# 依据：你 600 笔成交里 70% 是限价单（股票 276 笔限价 / 143 笔市价），2026 年的期权几乎都是限价单、当日有效。
#   股票、现金 ETF：限价单，买入价 = 现价 × (1 + limit_offset)，卖出价 = 现价 × (1 − limit_offset)，当日有效
#     （main.py 把默认 time_in_force 设成 DAY）。没成交的收盘撤单；目标还留在集合里，第二天按新价格重挂，直到成交。
#   期权：市价单 + MidFillModel（book.py）按中间价成交，代替"挂中间价的限价单"——
#     期权的分钟成交很稀，真用限价单在回测里大多成交不了。
# 数量 = 目标 − 已持有 − 已挂单（OrderSizing.get_unordered_quantity），先下释放保证金的单（卖出在前）。


class PatientLimitExecution(ExecutionModel):
    def __init__(self, limit_offset=0.002):
        super().__init__()
        self.limit_offset = limit_offset
        self.targets = PortfolioTargetCollection()

    def execute(self, algorithm, targets) -> None:
        self.targets.add_range(targets)
        if self.targets.is_empty:
            return
        for t in self.targets.order_by_margin_impact(algorithm):
            sec = algorithm.securities[t.symbol]
            if not sec.exchange.exchange_open or sec.price <= 0:
                continue
            q = OrderSizing.get_unordered_quantity(algorithm, t, sec)
            if q == 0:
                continue
            if t.symbol.security_type == SecurityType.OPTION:
                algorithm.market_order(t.symbol, q, tag="put")
            else:
                side = 1 if q > 0 else -1
                price = round(sec.price * (1 + side * self.limit_offset), 2)
                algorithm.limit_order(t.symbol, q, price, tag="limit")
        self.targets.clear_fulfilled(algorithm)
