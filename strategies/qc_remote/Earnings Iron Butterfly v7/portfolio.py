# region imports
from AlgorithmImports import *
from fly import LEG_SIDES
# endregion

# 3. 仓位（Portfolio Construction）：每只铁蝶做几张。
#
# 收到信号的 Insight 后，按 tag 找到铁蝶：
#   建仓信号：张数 = floor(单笔最大亏损 / 每张最大亏损)，不到 1 张就跳过；每条腿的目标 = 方向 × 张数
#     （卖出的腿是负数）。目标是"持有多少张"，不是"买卖多少张"，执行那边再减去已有的。
#   平仓信号（FLAT）：四条腿的目标都是 0。
# 一只铁蝶的 4 条 Insight 一起到，只处理一次。


class MaxLossSizing(PortfolioConstructionModel):
    def __init__(self, book, max_loss_per_trade=4000.0):
        super().__init__()
        self.book = book
        self.max_loss_per_trade = max_loss_per_trade

    def create_targets(self, algorithm, insights) -> List[PortfolioTarget]:
        targets, seen = [], set()
        for insight in insights:
            fly = self.book.flies.get(insight.tag)
            if fly is None or fly.key in seen:
                continue
            seen.add(fly.key)
            if insight.direction == InsightDirection.FLAT:
                targets += [PortfolioTarget(fly.legs[name], 0) for name in LEG_SIDES]
                continue
            fly.qty = int(self.max_loss_per_trade // fly.loss_per_contract)
            if fly.qty < 1:
                self.book.skip(fly, "每张最大亏损超过上限")
                continue
            fly.status = "sized"
            targets += [PortfolioTarget(fly.legs[name], side * fly.qty) for name, side in LEG_SIDES.items()]
        return targets

