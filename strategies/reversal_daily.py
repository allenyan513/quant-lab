"""Every trading day: among $10B+ companies, hold the 10 that fell the most
over the last 5 sessions, equal weight, filled at the next close.

The first strategy that trades every day (2026-10-27): it is here to make
the daily loop run end to end on the IBKR paper account - data, decision,
orders, fills, ledger - not because it is expected to make money. Short-
term reversal among large caps is a well-known effect that is mostly gone
after costs; anything this strategy shows is a starting point to improve
on, through the same pipeline.

A company needs all 5 daily returns to be scored (a gap in the prices is no
view, not a zero).
"""

import pandas as pd

from qf.strategy import Schedule, Strategy
from qf.strategy import construct as C


class ReversalDaily(Strategy):
    name = "reversal_daily"
    schedule = Schedule.daily()
    fill = "next_close"
    params = {"min_mcap": 10e9, "lookback": 5, "top": 10}

    def select(self, ctx):
        return ctx.universe(min_mcap=self.params["min_mcap"])

    def update(self, ctx, sids):
        r = ctx.returns(sids, lookback=self.params["lookback"])
        if len(r) < self.params["lookback"]:
            return pd.Series(float("nan"), index=sids)
        past = (1 + r).prod() - 1
        return -past.where(r.notna().all())

    def create_targets(self, ctx, scores):
        return C.equal_weight(C.top_k(scores, self.params["top"]))
