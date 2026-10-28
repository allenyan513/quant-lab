"""Benchmarks are strategies too: hold everything the strategy picks from.

Run through the same engine, a benchmark has the same universe, timing and
delistings as the strategy it judges - the structural answer to P10's
"benchmark trap": report both an equal- and a size-weighted one.
"""

from __future__ import annotations

import pandas as pd

from qf.data.context import Context
from qf.strategy import construct as C
from qf.strategy.base import Strategy


class HoldUniverse(Strategy):
    params = {"weighting": "equal"}

    def __init__(self, base: Strategy, weighting: str = "equal") -> None:
        if weighting not in ("equal", "size"):
            raise ValueError("weighting is 'equal' or 'size'")
        super().__init__(weighting=weighting)
        self.base = base
        self.name = f"{base.name}:universe_{weighting}"
        self.schedule = base.schedule
        self.fill = base.fill

    def select(self, ctx: Context) -> pd.Index:
        return self.base.select(ctx)

    def update(self, ctx: Context, sids: pd.Index) -> pd.Series:
        return pd.Series(1.0, index=sids)

    def create_targets(self, ctx: Context, scores: pd.Series) -> pd.Series:
        if self.params["weighting"] == "size":
            return C.cap_weight(scores.index, ctx.mcap(scores.index))
        return C.equal_weight(scores.index)
