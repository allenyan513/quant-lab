"""Step 2 of ensemble_21d_v3, portfolio construction: how much of each stock the alpha wants held."""
from quantlab.strategy import InsightDirection, PortfolioConstructionModel, PortfolioTarget, datetime, math

FREE_CASH = 0.0025          # same margin as PortfolioTarget.percent (FREE_PORTFOLIO_VALUE_PERCENTAGE in the engine)
# No new target below $1, the universe's own price floor. A bad close in the data (KS at $0.0045 on 2018-11-06, VVC at
# $0.03 on 2019-02-04, around their mergers) otherwise sized a holding into ~1 million shares.
MIN_PRICE = 1.0
BAND = 0.5                  # leave a holding alone while it is within 50% of its target
CAP = 2.0                   # no stock above twice the equal share


class InverseVolWeighting(PortfolioConstructionModel):
    """Hold every stock whose newest insight is UP and sell every other holding; it decides only how much, never what.
    Each stock gets a share of the equity in proportion to 1 / its 60-day volatility (insight.weight): a calm stock
    more, a wild one less, none above CAP times the equal share. Run at every close, it trades on each new rating day.

    A holding within BAND of its target is not traded, so small changes cost no orders. The portfolio never buys on
    borrowed cash (sized_targets). `drawdown_cut` (risk.py), asked at every close, says what share of the equity to
    invest (1 or 0); on a day that share changes, every holding is traded to its new target at once."""

    every_close = True                                       # the drawdown cut can change the share with no new insight

    def __init__(self, drawdown_cut):
        self.drawdown_cut, self.share = drawdown_cut, 1.0
        self.last_batch = None

    def create_targets(self, algorithm, insights):
        share = self.drawdown_cut.level(algorithm) if self.drawdown_cut else 1.0   # it sees every close
        newest = max((i.generated_time_utc for i in insights if i.generated_time_utc), default=None)
        if newest is None or (newest == self.last_batch and share == self.share):
            return []                                        # nothing new from the alpha or the drawdown cut
        self.last_batch = newest
        band = BAND if share == self.share else 0.0          # the share changed: trade everything to it
        self.share = share
        latest = {}
        for i in insights:                                   # newest insight per stock: a later FLAT overrides an UP
            cur = latest.get(i.symbol)
            if cur is None or (i.generated_time_utc or datetime.min) >= (cur.generated_time_utc or datetime.min):
                latest[i.symbol] = i
        up = {s: i for s, i in latest.items() if i.direction == InsightDirection.UP}
        price = {s: algorithm.portfolio[s].price for s in up}
        members = [s for s in up if math.isfinite(price[s]) and price[s] >= MIN_PRICE]
        weights = inverse_vol_weights(members, up, 1.0, CAP / len(members)) if members else {}
        value = algorithm.portfolio.total_portfolio_value * (1 - FREE_CASH) * share   # valued once
        out = sized_targets(algorithm, weights, price, value, band)
        keep = set(members)
        out += [PortfolioTarget(s, 0) for s in algorithm.portfolio.holdings() if s not in keep]   # sell signal: sell
        return out


def inverse_vol_weights(members, views, total: float, cap: float) -> dict:
    """Split `total` among members in proportion to 1 / volatility (views[s].weight), none above `cap`. A member with
    no volatility counts as the median one."""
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


def sized_targets(algorithm, weights: dict, price: dict, value: float, band: float) -> list:
    """Target shares for each stock in `weights` (its share of `value`), never buying on borrowed cash.

    A holding within `band` of its target keeps what it holds (no order for a small difference). On its own that rule
    would borrow: when the number of stocks grows, every old holding's target shrinks but stays within the band, while
    the new ones are bought in full, so the total can go over 100% (research_03 found up to 129%). So if the holdings
    left above their target add up to more than `value`, the most overweight are traded back to their target until
    the total fits."""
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
    return [PortfolioTarget(s, q) for s, q in target.items()]
