"""Step 1 of ensemble_21d_v3, alpha: which stocks to hold, and when to buy and sell them."""
from ensemble import FEATURES
from quantlab.strategy import AlphaModel, Insight, InsightDirection, math, pd, timedelta


class Ensemble21dAlpha(AlphaModel):
    """Every rating day, score the universe with the newest yearly model (ensemble.py) and keep a list of stocks to hold:
      1. sell: a stock leaves the list (a FLAT insight, the reason in `tag`) once it has been held at least `min_hold`
         calendar days and is no longer in the top `keep` share (or not rated at all). The model forecasts 21 trading
         days ahead and its daily rank is noisy, so a fresh pick is not sold on a dip;
      2. buy: a stock that enters the top `top` share joins the list, if it trades at least `min_adv` dollars a day
         (60-day median): thinly traded stocks cost too much to buy and sell (research_06);
      3. every stock on the list gets an UP insight (tag "buy" or "hold"), with 1 / its 60-day volatility as `weight`
         for the portfolio to size by, lasting 5 days so a missing rating day does not sell everything.
    A stock enters near the top (1%) but only needs the top 10% to stay: a buffer, so a score moving around one line
    does not make it trade."""

    def __init__(self, top: float, keep: float, min_hold: int, min_adv: float):
        self.top, self.keep, self.min_hold, self.min_adv = top, keep, min_hold, min_adv
        self.period = timedelta(days=5)
        self.since = {}                                # stock -> the rating day it joined the list
        self.last = None                               # the last rating day scored

    def update(self, algorithm, data):
        if "ensemble" not in algorithm.models:         # a backtest that starts after January: train on its first day
            algorithm.retrain()
            if "ensemble" not in algorithm.models:
                return []                              # no answers known yet to learn from
        x = algorithm.features(names=FEATURES, grid="D")
        if x.empty or x["date"].iloc[0] == self.last:
            return []                                  # no new rating day yet
        day = self.last = x["date"].iloc[0]
        key = algorithm.models.latest_info("ensemble")["key"]
        score = pd.Series(algorithm.models.latest("ensemble").predict(x), index=x.index)
        rank = score.rank(pct=True)                    # 1.0 = the best score of the day's universe
        out = []
        for s, since in list(self.since.items()):     # 1. sell
            age, r = (day - since).days, rank.get(s)
            if age < self.min_hold or (r is not None and r > 1 - self.keep):
                continue                               # too young to judge, or still good enough: hold
            why = "not rated today" if r is None else f"rank fell to the top {1 - r:.0%}, out of the top {self.keep:.0%}"
            out.append(Insight.price(s, self.period, InsightDirection.FLAT, magnitude=_num(score.get(s)),
                                     source_model=key, tag=f"sell: {why} after {age} days"))
            del self.since[s]
        for s in rank[rank > 1 - self.top].sort_values(ascending=False).index:   # 2. buy, best first
            if (_num(x["adv_60d"].get(s)) or 0) >= self.min_adv:
                self.since.setdefault(s, day)
        vol = x["vol_60d"]
        for s, since in self.since.items():           # 3. the list, with what the portfolio needs to size it
            v = vol.get(s)
            out.append(Insight.price(s, self.period, InsightDirection.UP, magnitude=_num(score.get(s)),
                                     confidence=_num(rank.get(s)), weight=1 / v if v is not None and v > 0 else None,
                                     source_model=key, tag="buy" if since == day else f"hold ({(day - since).days} days)"))
        return out


def _num(v) -> float | None:
    """A float, or None for a missing value (a stock on the list that was not rated today)."""
    return float(v) if v is not None and math.isfinite(v) else None
