"""Step 5 of a strategy: how target weights become trades.

    class MyStrategy(Strategy):
        execution = Execution(fill="next_close", min_trade=0.005)

    Execution().trades(current, target)    # the weights actually traded to

QuantConnect splits a strategy into five steps (universe selection ->
alpha -> portfolio construction -> risk -> execution, issue #87 A4); this is the last one. A
strategy's `fill = "..."` is the short form of `execution =
Execution(fill=...)`: Strategy keeps the two in step (base.py), and every
path - both backtest engines, the shadow ledger, IBKR paper - reads its
fill timing and its trade rules from here, so a rule cannot hold in one
and not the others.

fill        when a decision at a close is traded (design doc section 2):
            same_close, next_close (the default), next_open.
min_trade   a change in a holding smaller than this share of NAV is left
            undone - the holding keeps its current weight, the rest of
            the target is traded. A sale to zero is always done (QC's
            MinimumOrderMarginPortfolioPercentage is the same idea; IBKR
            paper used a flat $500 before it was here). 0 = trade every
            change, the default, so earlier results hold.

Every path calls trades() itself. The backtest calls it at the fill, on
the holdings as they have drifted by then; the paper paths call it at the
decision, on the holdings at the decision's close, and turn the result
into whole shares (the orders are fixed then). Only the moment differs.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

FILLS = ("same_close", "next_close", "next_open")


@dataclass(frozen=True)
class Execution:
    fill: str | None = None             # None: the strategy's `fill`
    min_trade: float = 0.0              # share of NAV

    def __post_init__(self) -> None:
        if self.fill is not None and self.fill not in FILLS:
            raise ValueError(f"fill must be one of {FILLS}, not {self.fill!r}")
        if not 0 <= self.min_trade < 1:
            raise ValueError(f"min_trade is a share of NAV in [0, 1), not {self.min_trade!r}")

    @property
    def default(self) -> bool:
        """True if it adds nothing to the fill timing (what every result
        before step 5 existed was run with)."""
        return self.min_trade == 0

    def small(self, current: pd.Series, target: pd.Series) -> pd.Index:
        """The companies whose change is too small to trade: still wanted
        (target != 0) and |target - current| < min_trade."""
        if not self.min_trade:
            return pd.Index([])
        sids = target.index.union(current.index)
        t, w = target.reindex(sids).fillna(0.0), current.reindex(sids).fillna(0.0)
        return sids[((t != 0) & ((t - w).abs() < self.min_trade)).to_numpy()]

    def trades(self, current: pd.Series, target: pd.Series) -> pd.Series:
        """The target to trade to: `target`, with each small change left
        at its current weight (a new holding too small to buy is not bought).

        A holding left where it drifted can hold more than its target, and
        then buying everything else in full spends cash the target kept -
        SUE $10B+ 2023-01..2026-09 with min_trade 0.5% averaged -1.1% cash,
        a margin loan nobody chose. So the buys give way, pro rata, until
        the book holds no more than the target does (none at all if the
        kept drift alone is over it: then only sales are done)."""
        skip = self.small(current, target)
        if not len(skip):
            return target
        sids = target.index.union(current.index)
        t, w = target.reindex(sids).fillna(0.0), current.reindex(sids).fillna(0.0)
        out = t.copy()
        out[skip] = w[skip]
        over = float(out.sum() - t.sum())
        buys = (out - w).clip(lower=0.0)
        if over > 0 and buys.sum() > 0:
            out = w + (out - w).clip(upper=0.0) + buys * max(0.0, 1 - over / float(buys.sum()))
        return out[out != 0]

    def describe(self) -> dict:
        return asdict(self)
