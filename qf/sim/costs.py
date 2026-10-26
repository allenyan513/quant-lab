"""Trading costs: what each dollar traded costs, by company size.

P5's table (half the bid-ask spread plus commission and impact, one way),
by market cap at the decision: every dollar bought or sold pays it.
"""

from __future__ import annotations

import pandas as pd

# (minimum market cap, cost per dollar traded, one way) - P5 / P8 SIZE_COST.
SIZE_TIERS = [(10e9, 0.0005), (2e9, 0.0015), (300e6, 0.0040), (0, 0.0150)]
BORROW_FEE = 0.02      # a year, on short positions (P5)


class Costs:
    def rate(self, mcap: pd.Series) -> pd.Series:
        raise NotImplementedError

    def describe(self) -> dict:
        return {"model": type(self).__name__}


class SizeTier(Costs):
    def __init__(self, tiers: list[tuple[float, float]] = SIZE_TIERS) -> None:
        self.tiers = sorted(tiers, reverse=True)

    def rate(self, mcap: pd.Series) -> pd.Series:
        """A company without a market cap pays the smallest tier's rate."""
        out = pd.Series(self.tiers[-1][1], index=mcap.index, dtype=float)
        m = mcap.fillna(0)
        for floor, c in reversed(self.tiers):
            out[m >= floor] = c
        return out

    def describe(self) -> dict:
        return {"model": "SizeTier", "tiers": self.tiers}


class NoCosts(Costs):
    """For benchmarks that stand for an index fund."""

    def rate(self, mcap: pd.Series) -> pd.Series:
        return pd.Series(0.0, index=mcap.index)
