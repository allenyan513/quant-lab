"""SUE as a market-neutral book among $10B+ companies: long the best
surprises, short the worst, every sector netting to zero and the book's
beta to zero, built by the optimiser (qf/strategy/optimize.py).

Scores as SueLargeCaps (P10). Each month end: maximise the SUE score minus
trading costs, at most 2% in any one name, 100/100 gross, and at most 30%
one-way turnover. Borrow fees and the margin limit are charged by the
engine (qf/sim/financing.py).
"""

from qf.sim.costs import SizeTier
from qf.strategy import Schedule, Strategy
from qf.strategy import construct as C
from qf.strategy import signals as S
from qf.strategy.optimize import beta, optimize


class SueMarketNeutral(Strategy):
    name = "sue_market_neutral"
    schedule = Schedule.month_end()
    params = {"min_mcap": 10e9, "max_age_days": 120, "rank_min_group": 10, "max_weight": 0.02,
              "turnover": 0.30, "optimizer": True, "top": 0.2}

    def select(self, ctx):
        return ctx.universe(min_mcap=self.params["min_mcap"])

    def update(self, ctx, sids):
        everyone = ctx.universe()
        sue = ctx.latest("earnings", everyone, ["sue"], max_age_days=self.params["max_age_days"])["sue"]
        rank = S.sector_rank(sue, ctx.sector(everyone), min_group=self.params["rank_min_group"])
        return (rank - 0.5).reindex(sids)                     # no SUE = no view (not the middle)

    def create_targets(self, ctx, scores):
        if not self.params["optimizer"]:                       # the naive book, for comparison
            return C.long_short(scores, self.params["top"], within=ctx.sector(scores.index))
        sids = scores.dropna().index
        held = ctx.portfolio
        names = sids.union(held.index)
        cost = SizeTier().rate(ctx.mcap(names))
        return optimize(scores.dropna(), held, sectors=ctx.sector(names), betas=beta(ctx, names), net=0.0,
                        gross=2.0, max_weight=self.params["max_weight"], sector_neutral=True, beta_neutral=True,
                        turnover=None if held.empty else self.params["turnover"], cost=cost)
