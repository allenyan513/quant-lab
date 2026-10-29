# region imports
from AlgorithmImports import *
from dataclasses import dataclass
# endregion

# 五个部分共用的东西：股票池和回调信号、每张卖出的看跌期权（Put）、账本（Book）、中间价成交模型。
#
# 一张看跌期权的状态，按时间先后：
#   prepared   10:05 信号（alpha.py ShortPutAlpha）在回调的股票上选好合约并订阅
#   signaled   10:20 有了报价、权利金够，发 DOWN Insight
#   sized      同一刻 仓位（portfolio.py）算出张数
#   rejected   同一刻 风控（risk.py）因为看跌期权总名义金额超上限砍掉
#   open       卖出成交（main.py on_order_event 记下权利金）
#   closing    信号发出平仓（赚够了 / 快到期还在价内），或风控止损
#   closed     买回成交 / 到期作废 / 被指派，账本记一行盈亏
#   skipped    没有合适的合约、没有报价、权利金太少


class MidFillModel(ImmediateFillModel):
    """期权市价单按中间价成交（代替你实际用的"挂中间价的限价单"），没有双边报价时退回默认成交"""

    def market_fill(self, asset, order):
        fill = super().market_fill(asset, order)
        if asset.bid_price > 0 and asset.ask_price > 0:
            fill.fill_price = (asset.bid_price + asset.ask_price) / 2
        return fill


def mid(sec) -> float:
    if sec.bid_price > 0 and sec.ask_price > 0:
        return (sec.bid_price + sec.ask_price) / 2
    return sec.price


@dataclass
class Put:
    contract: object         # 期权 Symbol
    underlying: object       # 股票 Symbol
    ticker: str
    strike: float
    expiry: object           # datetime
    status: str = "prepared"
    qty: int = 0             # 卖出的张数（正数）
    premium: float = 0.0     # 每股权利金（成交价）
    opened: object = None
    reason: str = ""         # 平仓原因：profit / stop / expiry / expired / assigned


class Book:
    """五个部分拿着同一个 Book 交接：选股写 members，信号写 dips 和 puts，main.py 的成交回报写开平仓。"""

    def __init__(self, cash_etf: str):
        self.cash_etf = cash_etf
        self.cash_symbol = None  # main.py 订阅现金 ETF 后填
        self.members = set()     # 当月股票池（Symbol）
        self.dips = {}           # 今天回调信号为真的股票 -> 20 日涨幅在自己过去一年里的分位（越小跌得越多）
        self.puts = {}           # 期权 Symbol -> Put
        self.closed = []         # 平掉的看跌期权，每张一行：只存盈亏和原因（QC 条款：数据值不出云）
        self.counts = {}         # 计数：加仓次数、跳过原因……

    def count(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n

    def with_status(self, *status) -> list:
        return [p for p in self.puts.values() if p.status in status]

    def put_on(self, underlying) -> bool:
        """这只股票上是不是已经有一张没平的看跌期权（同一只股票同时只卖一张）"""
        live = ("prepared", "signaled", "sized", "open", "closing")
        return any(p.underlying == underlying and p.status in live for p in self.puts.values())

    def put_notional(self) -> float:
        """已卖出（含正要卖出）的看跌期权名义金额 = 行权价 × 100 × 张数"""
        return sum(p.strike * 100 * p.qty for p in self.with_status("sized", "open", "closing"))

    def skip(self, put, reason: str) -> None:
        if put is not None:
            put.status = "skipped"
        self.count(f"跳过: {reason}")

    def record_close(self, algorithm, put, exit_price: float, reason: str) -> None:
        put.status, put.reason = "closed", reason
        pnl = (put.premium - exit_price) * 100 * put.qty
        days = (algorithm.time - put.opened).days if put.opened else 0
        kept = 1 - exit_price / put.premium if put.premium > 0 else 0.0
        self.closed.append({"ticker": put.ticker, "reason": reason, "qty": put.qty, "days": days,
                            "kept": round(kept, 3), "pnl": round(pnl, 2)})
