"""P10.5's size-weighted winner: among $10B+ companies, hold the best fifth by
return on capital within each sector, weighted by market cap, monthly.

Scoring as P9's features: rank within the sector across the whole eligible
universe (groups of 30+), minus 0.5, missing = 0; fifths cut inside $10B+.
"""

from qf.strategy import Schedule, Strategy
from qf.strategy import construct as C
from qf.strategy import signals as S


class RocLargeCaps(Strategy):
    name = "roc_large_caps"
    schedule = Schedule.month_end()
    params = {"min_mcap": 10e9, "top": 0.2, "weighting": "size", "rank_min_group": 30, "pick_min_group": 10}

    def select(self, ctx):
        return ctx.universe(min_mcap=self.params["min_mcap"])

    def update(self, ctx, sids):
        everyone = ctx.universe()
        roc = ctx.monthly(["return_on_capital"], everyone)["return_on_capital"]
        rank = S.sector_rank(roc, ctx.sector(everyone), min_group=self.params["rank_min_group"])
        return S.centered(rank).reindex(sids)

    def create_targets(self, ctx, scores):
        picks = C.top_fraction(scores, self.params["top"], within=ctx.sector(scores.index),
                               min_group=self.params["pick_min_group"])
        if self.params["weighting"] == "size":
            return C.cap_weight(picks, ctx.mcap(picks))
        return C.equal_weight(picks)
