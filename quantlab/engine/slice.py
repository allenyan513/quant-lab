"""The Slice and TradeBar that on_data receives.

A daily bar is handed to the algorithm at the moment it ends (the close, 16:00; half-day 13:00). TradeBar.time is 00:00 of that day (the start),
end_time is the close, same as QC. Prices are raw prices (the last bar's adjusted and raw prices are the same).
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
    """Symbol -> TradeBar. slice[symbol], slice.bars, slice.contains_key(symbol)."""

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

    # layer 2 data (dividends, splits, delistings) is not provided in the current version: empty ones are given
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
