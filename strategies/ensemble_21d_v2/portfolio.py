"""Step 2 of ensemble_21d_v2, portfolio construction: equal weight, but leave a holding alone while it is near its target."""
from AlgorithmImports import InsightDirection, PortfolioConstructionModel, PortfolioTarget, datetime, math

FREE_CASH = 0.0025          # same margin as PortfolioTarget.percent (FREE_PORTFOLIO_VALUE_PERCENTAGE in the engine)
# No new target below $1, the universe's own price floor. A bad close in the data (KS at $0.0045 on 2018-11-06, VVC at
# $0.03 on 2019-02-04, around their mergers) otherwise sized a slot into ~1 million shares, which the engine then valued
# at the last good close: the book showed millions that were never there, and the next day's targets were sized on it.
MIN_PRICE = 1.0


class BandedEqualWeighting(PortfolioConstructionModel):
    """Equal weight like EqualWeightingPortfolioConstructionModel, but a stock already held is left alone while its share
    count is within `band` of its new target (0.5 = between half and one and a half times the target). Without this,
    every day's small change in the number of picks re-sized all ~600 holdings, about 290 orders a day, and the minimum
    fee of $1 per order cost about 4-5% a year.

    Targets are worked out here instead of through EqualWeightingPortfolioConstructionModel: that one calls
    PortfolioTarget.percent for each stock, which values the whole portfolio again every time (600 targets x 600
    holdings a day, and each price lookup scans every stock ever traded), so a 15-year backtest slowed down year by
    year. Here the portfolio is valued once per call. Nothing fills between the targets, so the shares are the same."""

    def __init__(self, band: float = 0.5):
        self.band = band

    def create_targets(self, algorithm, insights):
        latest = {}
        for i in insights:                                   # newest insight per stock, as the engine's model does
            cur = latest.get(i.symbol)
            if cur is None or (i.generated_time_utc or datetime.min) >= (cur.generated_time_utc or datetime.min):
                latest[i.symbol] = i
        up = [s for s, i in latest.items() if i.direction == InsightDirection.UP]
        out = []
        if up:
            each = algorithm.portfolio.total_portfolio_value * (1 - FREE_CASH) / len(up)   # valued once
            for s in up:
                price = algorithm.portfolio[s].price
                if not math.isfinite(price) or price < MIN_PRICE:
                    continue                                 # no (sane) price: no target, like PortfolioTarget.percent
                want = math.trunc(each / price)
                have = algorithm.portfolio[s].quantity
                if want > 0 and have > 0 and abs(want - have) <= self.band * want:
                    want = have                              # close enough: keep what we hold, no order
                out.append(PortfolioTarget(s, want))
        keep = set(up)
        out += [PortfolioTarget(s, 0) for s in algorithm.portfolio.holdings() if s not in keep]   # no view: sell
        return out
