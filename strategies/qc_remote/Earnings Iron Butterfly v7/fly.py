# region imports
from AlgorithmImports import *
from dataclasses import dataclass, field
from datetime import date
# endregion

# 五个部分共用的东西：一只铁蝶从挑中到平仓的记录（Fly）、所有铁蝶的账本（FlyBook）、中间价成交模型。
#
# 一只铁蝶的状态，按时间先后：
#   prepared   15:15 选股（universe.py）订阅好合约
#   signaled   15:30 信号（alpha.py）用报价选好行权价和翅膀，发出 4 条 Insight
#   sized      同一刻 仓位（portfolio.py）算出张数
#   rejected   同一刻 风控（risk.py）因为持仓已满砍掉
#   open       同一刻 执行（execution.py）四条腿都成交
#   failed     同一刻 执行时没有全部成交，已成交的腿平掉
#   closing    平仓日 10:30 信号发出平仓（FLAT）Insight，先记下这一刻的报价
#   closed     同一刻 执行平掉四条腿，账本记一行盈亏
#   skipped    任何一步因为规则跳过（没有报价、张数 < 1 ……），原因记在 FlyBook.skips

# 四条腿：卖出 ATM call / put，买入两边翅膀。+1 = 买，−1 = 卖（开仓方向）
LEG_SIDES = {"short_call": -1, "short_put": -1, "long_call": 1, "long_put": 1}


class MidFillModel(ImmediateFillModel):
    """市价单按下单那一刻的中间价成交（照朋友 Sheet 的假设），没有双边报价时退回默认成交"""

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
class Fly:
    # 选股时就知道的
    key: str                 # 证券 ID|财报日，和模型的样本外预测文件一致；也用作 Insight 的 tag
    ticker: str
    report_date: date
    when: str                # bmo / amc
    entry_date: date
    exit_date: date
    pred: float              # 模型预测的 fly_ror
    pred_rank: float         # 预测值在当季的排名（0–1）
    equity: object = None    # 股票 Symbol
    expiry: object = None
    contracts: list = field(default_factory=list)  # 订阅了的期权合约
    status: str = "prepared"
    # 信号算出来的
    legs: dict = field(default_factory=dict)       # 腿名 -> 期权 Symbol
    price: float = 0.0
    strike: float = 0.0
    width: float = 0.0
    straddle: float = 0.0
    atm_spread: float = 0.0
    credit_mid: float = 0.0
    credit_bidask: float = 0.0
    loss_per_contract: float = 0.0
    # 仓位、执行填的
    qty: int = 0
    entry_time: object = None
    credit_fill: float = 0.0
    order_ids: list = field(default_factory=list)
    # 平仓时
    debit_mid: float = 0.0
    debit_bidask: float = 0.0


class FlyBook:
    """所有铁蝶的账本。五个部分都拿着同一个 FlyBook，靠它交接（Insight 的 tag 就是 Fly.key）。"""

    def __init__(self):
        self.flies = {}        # key -> Fly
        self.by_symbol = {}    # 期权 Symbol -> key（执行时把目标归到哪只铁蝶）
        self.last_open = {}    # ticker -> 最近一次建仓日（同一只票 20 天内只做一次）
        self.fees = {}         # order_id -> 佣金
        self.trades = []       # 平仓后的逐笔明细
        self.skips = {}        # 跳过原因 -> 次数

    def add(self, fly: Fly) -> None:
        self.flies[fly.key] = fly

    def set_legs(self, fly: Fly, legs: dict) -> None:
        fly.legs = legs
        for s in legs.values():
            self.by_symbol[s] = fly.key

    def skip(self, fly, reason: str, n: int = 1) -> None:
        if fly is not None:
            fly.status = "skipped"
        self.skips[reason] = self.skips.get(reason, 0) + n

    def with_status(self, *statuses) -> list:
        return [f for f in self.flies.values() if f.status in statuses]

    def has_open(self, ticker: str) -> bool:
        return any(f.ticker == ticker and f.status in ("open", "closing") for f in self.flies.values())

    def forget(self, fly: Fly) -> None:
        for s in fly.legs.values():
            self.by_symbol.pop(s, None)
        self.flies.pop(fly.key, None)

    def record_close(self, algorithm, fly: Fly, tickets) -> dict:
        """平仓成交后记一行。pnl_fill = 按中间价成交、扣佣金；pnl_bidask = 同样的交易如果卖收 bid、买付 ask"""
        debit_fill = sum(x.quantity_filled * x.average_fill_price for x in tickets) / fly.qty
        fees = sum(self.fees.get(i, 0) for i in fly.order_ids + [x.order_id for x in tickets])
        exit_price = algorithm.securities[fly.equity].price
        n100 = fly.qty * 100
        row = {
            "key": fly.key,
            "ticker": fly.ticker,
            "report_date": str(fly.report_date),
            "when": fly.when,
            "pred": round(fly.pred, 4),
            "pred_rank": round(fly.pred_rank, 4),
            "entry": str(fly.entry_time),
            "exit": str(algorithm.time),
            "expiry": str(fly.expiry.date()),
            "S_entry": round(fly.price, 2),
            "S_exit": round(exit_price, 2),
            "K": fly.strike,
            "width": fly.width,
            "iv_pct": round(fly.straddle / fly.strike * 100, 2),
            "move_pct": round(abs(exit_price / fly.price - 1) * 100, 2),
            "atm_spread_pct": round(fly.atm_spread * 100, 1),
            "qty": fly.qty,
            "max_loss": round(fly.loss_per_contract * fly.qty, 2),
            "credit_mid": round(fly.credit_mid, 2),
            "credit_bidask": round(fly.credit_bidask, 2),
            "credit_fill": round(fly.credit_fill, 2),
            "debit_mid": round(fly.debit_mid, 2),
            "debit_bidask": round(fly.debit_bidask, 2),
            "debit_fill": round(debit_fill, 2),
            "fees": round(fees, 2),
            "pnl_fill": round((fly.credit_fill - debit_fill) * n100 - fees, 2),
            "pnl_bidask": round((fly.credit_bidask - fly.debit_bidask) * n100 - fees, 2),
        }
        self.trades.append(row)
        fly.status = "closed"
        return row

