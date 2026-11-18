"""P10.5's winner: among $10B+ companies, hold the best fifth by SUE within
each sector, equal weight, rebalanced every month end.

Scoring exactly as P10: SUE (announcement at most 120 days old) ranked within
its sector across the WHOLE eligible universe, minus 0.5, missing = 0 (the
middle); the fifths are then cut inside the $10B+ companies, sector by
sector (groups of 10+).
"""

from qf.strategy import Schedule, Strategy
from qf.strategy import construct as C
from qf.strategy import signals as S


class SueLargeCaps(Strategy):
    name = "sue_large_caps"
    schedule = Schedule.month_end()
    params = {"min_mcap": 10e9, "top": 0.2, "max_age_days": 120, "rank_min_group": 10, "pick_min_group": 10}

    def select(self, ctx):
        return ctx.universe(min_mcap=self.params["min_mcap"])

    def update(self, ctx, sids):
        everyone = ctx.universe()
        sue = ctx.latest("earnings", everyone, ["sue"], max_age_days=self.params["max_age_days"])["sue"]
        rank = S.sector_rank(sue, ctx.sector(everyone), min_group=self.params["rank_min_group"])
        return S.centered(rank).reindex(sids)

    def create_targets(self, ctx, scores):
        picks = C.top_fraction(scores, self.params["top"], within=ctx.sector(scores.index),
                               min_group=self.params["pick_min_group"])
        return C.equal_weight(picks)
