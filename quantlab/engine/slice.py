"""on_data 收到的 Slice 和 TradeBar。

日线在它结束的时刻（收盘，16:00；半日市 13:00）交给算法。TradeBar.time 是这一天的 00:00（开始），
end_time 是收盘时刻，和 QC 一样。价格是原始价（最后一根日线的复权价和原始价相同）。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .symbol import Symbol


@dataclass
class TradeBar:
    symbol: Symbol
    time: datetime
    end_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def value(self) -> float:
        return self.close

    @property
    def price(self) -> float:
        return self.close

    @property
    def period(self):
        return self.end_time - self.time


class Slice(dict):
    """Symbol → TradeBar。slice[symbol]、slice.bars、slice.contains_key(symbol)。"""

    def __init__(self, time: datetime, bars: dict[Symbol, TradeBar]):
        super().__init__(bars)
        self.time = time

    @property
    def bars(self) -> dict[Symbol, TradeBar]:
        return dict(self)

    @property
    def has_data(self) -> bool:
        return len(self) > 0

    def contains_key(self, symbol) -> bool:
        return symbol in self

    def get(self, symbol, default=None):
        return dict.get(self, symbol, default)

    # 第二层的数据（分红、拆股、退市事件）当前版本不提供：给空的
    @property
    def splits(self) -> dict:
        return {}

    @property
    def dividends(self) -> dict:
        return {}

    @property
    def delistings(self) -> dict:
        return {}

    @property
    def symbol_changed_events(self) -> dict:
        return {}

    @property
    def quote_bars(self) -> dict:
        return {}

    @property
    def ticks(self) -> dict:
        return {}
