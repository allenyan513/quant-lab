"""Step 2 of ensemble_21d_v2, portfolio construction: three ways to turn the alpha's insights into target shares."""
from quantlab.strategy import InsightDirection, PortfolioConstructionModel, PortfolioTarget, datetime, math, timedelta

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

    def __init__(self, band: float = 0.5, no_borrow: bool = False, top_up: float = 0.0):
        self.band = band
        self.no_borrow = no_borrow                           # True: size with sized_targets, never above 100% (research_03)
        self.top_up = top_up                                 # with no_borrow: top up holdings once this share is idle cash (research_04)

    def create_targets(self, algorithm, insights):
        latest = {}
        for i in insights:                                   # newest insight per stock, as the engine's model does
            cur = latest.get(i.symbol)
            if cur is None or (i.generated_time_utc or datetime.min) >= (cur.generated_time_utc or datetime.min):
                latest[i.symbol] = i
        up = [s for s, i in latest.items() if i.direction == InsightDirection.UP]
        out = []
        if up and self.no_borrow:
            price = {s: algorithm.portfolio[s].price for s in up}
            each = 1 / len(up)                               # the same share as below; a stock with no sane price is skipped
            weights = {s: each for s in up if math.isfinite(price[s]) and price[s] >= MIN_PRICE}
            value = algorithm.portfolio.total_portfolio_value * (1 - FREE_CASH)
            out = sized_targets(algorithm, weights, price, value, self.band, self.top_up)
        elif up:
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


class SlotPortfolio(PortfolioConstructionModel):
    """A fixed number of slots, filled the way a person keeps a stock list (research_02_portfolio_construction.ipynb).

    The alpha (ranked=True) gives every stock in the day's top `keep` share with its rank. On each rebalance day:
      1. keep: a holding stays while it is still in the top `keep` share (e.g. top 5%), however long ago it was bought;
      2. sell: a holding that fell out of the top `keep` share (or has no price);
      3. buy: free slots go to the best-ranked stocks not held (with 50 slots and ~2,800 stocks, mostly the top 1-2%).
    So a stock comes in near the top, but only needs a top-5% score to stay: a small move of the score around a line
    does not make it trade (a buffer). There is no timer: a stock is sold because its score fell, not because a month
    passed. Free slots are always filled, so the money stays invested as in the other constructions.

    Each slot is 1 / slots of the portfolio (an empty slot stays in cash), so a position's size does not change with the
    number of picks. weighting="inverse_vol": the filled slots share the same total in proportion to 1 / 60-day
    volatility (insight.weight), each capped at `cap` times the equal share, so a calm stock gets more and a wild one less.
    rebalance="weekly": trade only on the first day of each week a rebalance is due (Monday, or the next trading day).
    min_hold (calendar days): a stock bought less than min_hold days ago is kept whatever its score; the model forecasts
    21 trading days ahead, and its daily rank is noisy (research_02, step 2), so selling on the first dip trades on noise.
    A kept holding within `band` of its target is not traded, as in BandedEqualWeighting."""

    def __init__(self, slots: int = 50, keep: float = 0.05, rebalance: str = "daily",
                 weighting: str = "equal", band: float = 0.5, cap: float = 2.0, min_hold: int = 0):
        if rebalance not in ("daily", "weekly") or weighting not in ("equal", "inverse_vol"):
            raise ValueError(f"unknown rebalance {rebalance!r} or weighting {weighting!r}")
        self.slots, self.keep = slots, keep
        self.rebalance, self.weighting, self.band, self.cap = rebalance, weighting, band, cap
        self.min_hold = timedelta(days=min_hold)
        self.last_week = None
        self.bought = {}                                     # stock -> when this construction decided to buy it

    def create_targets(self, algorithm, insights):
        newest = max((i.generated_time_utc for i in insights if i.generated_time_utc), default=None)
        today = {i.symbol: i for i in insights if i.generated_time_utc == newest and i.direction == InsightDirection.UP}
        if not today:
            return []                                        # no views at all: change nothing
        if self.rebalance == "weekly":
            week = algorithm.time.isocalendar()[:2]
            if week == self.last_week:
                return []                                    # this week's rebalance is done
            self.last_week = week
        held = [s for s in algorithm.portfolio.holdings() if algorithm.portfolio[s].quantity > 0]
        price = {s: algorithm.portfolio[s].price for s in set(held) | set(today)}
        sane = {s for s, p in price.items() if math.isfinite(p) and p >= MIN_PRICE}
        young = {s for s in held if algorithm.time - self.bought.get(s, datetime.min) < self.min_hold}
        kept = [s for s in held if s in sane and (s in young or (s in today and today[s].confidence > 1 - self.keep))]
        free = max(self.slots - len(kept), 0)
        new = sorted((s for s in today if s not in held and s in sane), key=lambda s: -today[s].confidence)[:free]
        members = kept + new
        for s in new:
            self.bought[s] = algorithm.time
        for s in [s for s in self.bought if s not in members]:
            del self.bought[s]
        weights = self._weights(members, today)
        value = algorithm.portfolio.total_portfolio_value * (1 - FREE_CASH)       # valued once
        out = []
        for s in members:
            want = math.trunc(value * weights[s] / price[s])
            have = algorithm.portfolio[s].quantity
            if want > 0 and have > 0 and abs(want - have) <= self.band * want:
                want = have                                  # close enough: keep what we hold, no order
            out.append(PortfolioTarget(s, want))
        keep = set(members)
        out += [PortfolioTarget(s, 0) for s in algorithm.portfolio.holdings() if s not in keep]   # fell out: sell
        return out

    def _weights(self, members, today) -> dict:
        """Each member's share of the portfolio: 1 / slots, or the same total split by 1 / volatility (capped)."""
        if not members:
            return {}
        each = 1 / self.slots
        if self.weighting == "equal":
            return {s: each for s in members}
        return inverse_vol_weights(members, today, each * len(members), self.cap * each)   # the money equal weights would use


class SignalWeighting(PortfolioConstructionModel):
    """Step 2 when the alpha gives buy and sell signals (Ensemble21dSignalAlpha, research_03): hold every stock whose
    newest insight is UP and sell every other holding. It decides only how much, never what:
    weighting="inverse_vol" splits the whole portfolio by 1 / 60-day volatility (insight.weight), each capped at `cap`
    times the equal share; "equal" gives each the same. rebalance="weekly" trades on the first rating day of each week,
    so a week's buys and sells go out together; "daily" on every new rating day. A holding within `band` of its target
    is not traded, as in BandedEqualWeighting.

    exposure (research_05): overlays from risk.py (VolTarget, MarketFilter, DrawdownCut), asked at every close; the
    portfolio invests the smallest share they give (1.0 = all). On a day the share changes, every holding is traded to
    its new target (no band), so the whole portfolio moves to the new share at once."""

    every_close = True                                       # the alpha's list can stay the same with new weights

    def __init__(self, weighting: str = "inverse_vol", rebalance: str = "weekly", band: float = 0.5, cap: float = 2.0,
                 top_up: float = 0.0, exposure=()):
        if rebalance not in ("daily", "weekly") or weighting not in ("equal", "inverse_vol"):
            raise ValueError(f"unknown rebalance {rebalance!r} or weighting {weighting!r}")
        self.weighting, self.rebalance, self.band, self.cap = weighting, rebalance, band, cap
        self.top_up = top_up                                 # top up holdings once this share is idle cash (research_04)
        self.exposure, self.share = list(exposure), 1.0      # overlays, and the share invested now
        self.last_batch = self.last_week = None

    def create_targets(self, algorithm, insights):
        share = min([e.level(algorithm) for e in self.exposure], default=1.0)   # every overlay sees every close
        newest = max((i.generated_time_utc for i in insights if i.generated_time_utc), default=None)
        if newest is None or (newest == self.last_batch and share == self.share):
            return []                                        # nothing new from the alpha or the overlays
        self.last_batch = newest
        band = self.band if share == self.share else 0.0     # the share changed: trade everything to it
        self.share = share
        if self.rebalance == "weekly":
            week = algorithm.time.isocalendar()[:2]
            if week == self.last_week:
                return []                                    # this week's rebalance is done
            self.last_week = week
        latest = {}
        for i in insights:                                   # newest insight per stock: a later FLAT overrides an UP
            cur = latest.get(i.symbol)
            if cur is None or (i.generated_time_utc or datetime.min) >= (cur.generated_time_utc or datetime.min):
                latest[i.symbol] = i
        up = {s: i for s, i in latest.items() if i.direction == InsightDirection.UP}
        price = {s: algorithm.portfolio[s].price for s in up}
        members = [s for s in up if math.isfinite(price[s]) and price[s] >= MIN_PRICE]
        if not members:
            weights = {}
        elif self.weighting == "equal":
            weights = {s: 1 / len(members) for s in members}
        else:
            weights = inverse_vol_weights(members, up, 1.0, self.cap / len(members))
        value = algorithm.portfolio.total_portfolio_value * (1 - FREE_CASH) * share   # valued once
        out = sized_targets(algorithm, weights, price, value, band, self.top_up)
        keep = set(members)
        out += [PortfolioTarget(s, 0) for s in algorithm.portfolio.holdings() if s not in keep]   # sell signal: sell
        return out


def sized_targets(algorithm, weights: dict, price: dict, value: float, band: float, top_up: float = 0.0) -> list:
    """Target shares for each stock in `weights` (its share of `value`), never buying on borrowed cash.

    A holding within `band` of its target is left alone (no order for a small difference). Left alone on its own, that
    rule borrows: when the number of stocks grows, every old holding's target shrinks but stays within the band, while
    the new ones are bought in full, so the total goes over 100% (research_03 found A at up to 129% of its equity).
    So if the holdings left above their target add up to more than `value`, the most overweight are traded back to
    their target until the total fits.

    The band also leaves holdings below their target alone, so cash piles up: a sale often brings back more than the
    next buy spends, and nobody below target is topped up (research_03: ~8% of the equity idle on average). top_up > 0
    is the mirror step: once more than that share of `value` would be left idle, the holdings furthest below their
    target are bought back up to it, the biggest shortfall first, until the idle cash is under the line again.
    0 (the default) leaves the cash idle, as before."""
    target, want = {}, {}
    for s, w in weights.items():
        want[s] = math.trunc(value * w / price[s])
        have = algorithm.portfolio[s].quantity
        close = want[s] > 0 and have > 0 and abs(want[s] - have) <= band * want[s]
        target[s] = have if close else want[s]               # close enough: keep what we hold, no order
    total = sum(q * price[s] for s, q in target.items())
    over = sorted((s for s in target if target[s] > want[s]), key=lambda s: -(target[s] - want[s]) * price[s])
    for s in over:                                           # the biggest excess first
        if total <= value:
            break
        total -= (target[s] - want[s]) * price[s]
        target[s] = want[s]
    if top_up > 0 and value - total > top_up * value:
        under = sorted((s for s in target if target[s] < want[s]), key=lambda s: -(want[s] - target[s]) * price[s])
        for s in under:                                      # the biggest shortfall first
            idle = value - total
            if idle <= top_up * value:
                break
            add = min(want[s] - target[s], math.trunc(idle / price[s]))   # up to the target, with the cash there is
            target[s] += add
            total += add * price[s]
    return [PortfolioTarget(s, q) for s, q in target.items()]


def inverse_vol_weights(members, views, total: float, cap: float) -> dict:
    """Split `total` among members in proportion to 1 / volatility (views[s].weight), none above `cap`: a calm stock
    gets more, a wild one less. A member with no volatility (or not in views) counts as the median one."""
    inv = {s: views[s].weight for s in members if s in views and views[s].weight}
    fill = sorted(inv.values())[len(inv) // 2] if inv else 1.0
    raw = {s: inv.get(s, fill) for s in members}
    w = {s: total * r / sum(raw.values()) for s, r in raw.items()}
    for _ in range(10):                                      # cap, and give the excess to the rest
        over = {s for s, x in w.items() if x > cap}
        if not over:
            break
        spare = sum(w[s] - cap for s in over)
        rest = {s: x for s, x in w.items() if s not in over and x < cap}
        for s in over:
            w[s] = cap
        if not rest:
            break
        scale = sum(rest.values())
        for s, x in rest.items():
            w[s] = x + spare * x / scale
    return w
