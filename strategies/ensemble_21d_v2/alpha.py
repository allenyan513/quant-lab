"""Step 1 of ensemble_21d_v2, alpha: which stocks to hold, scored by the newest yearly model (ensemble.py)."""
from ensemble import FEATURES
from quantlab.strategy import AlphaModel, Insight, InsightDirection, math, pd, timedelta


def score_today(algorithm, alpha):
    """Score the day's universe with the newest yearly model, once per rating day: (day, model key, scores, features),
    or None when there is no model yet or no new rating day (alpha.last remembers the last one scored)."""
    if "ensemble" not in algorithm.models:             # a backtest that starts after January: train on its first day
        algorithm.retrain()
        if "ensemble" not in algorithm.models:
            return None                                # no answers known yet to learn from
    x = algorithm.features(names=FEATURES, grid="D")
    if x.empty:
        return None
    day = x["date"].iloc[0]
    if day == alpha.last:
        return None                                    # no new rating day yet
    alpha.last = day
    key = algorithm.models.latest_info("ensemble")["key"]
    score = pd.Series(algorithm.models.latest("ensemble").predict(x), index=x.index)
    return day, key, score, x


class Ensemble21dAlpha(AlphaModel):
    """Every trading day, score the day's universe with the newest yearly model (ensemble.py: LightGBM + logistic
    regression, trained inside this backtest on answers already known) and emit an UP insight for each stock in the top
    `top` share. Each insight lasts `hold_days` calendar days (about 21 trading days), so a pick is held for about four
    weeks unless it is picked again, which extends it.

    ranked=True (for SlotPortfolio, portfolio.py): each insight also carries the stock's rank in the day's universe as
    `confidence` (0.99 = better than 99% of stocks) and 1 / its 60-day volatility as `weight`, for the portfolio to size
    by risk if it wants. The insight then only says "where the stock stands today": hold_days is a few days, and the
    portfolio decides what to buy and when to sell.

    algorithm.features() gives only the newest rating day visible now, and orders fill at the next open: nothing from
    the future is used."""

    def __init__(self, top: float = 0.10, hold_days: int = 30, ranked: bool = False):
        self.top = top
        self.hold = timedelta(days=hold_days)
        self.ranked = ranked
        self.last = None

    def update(self, algorithm, data):
        scored = score_today(algorithm, self)
        if scored is None:
            return []
        _, key, score, x = scored
        rank = score.rank(pct=True)                    # 1.0 = the best score of the day's universe
        picks = score[rank > 1 - self.top]
        if not self.ranked:
            return [Insight.price(s, self.hold, InsightDirection.UP, magnitude=float(v), source_model=key)
                    for s, v in picks.items()]
        vol = x["vol_60d"].reindex(picks.index)         # 60-day volatility, known at the rating day
        return [Insight.price(s, self.hold, InsightDirection.UP, magnitude=float(v), confidence=float(rank[s]),
                              weight=float(1 / vol[s]) if vol[s] > 0 else None, source_model=key)
                for s, v in picks.items()]


class Ensemble21dSignalAlpha(AlphaModel):
    """Buy and sell signals from the same scores (research_03_sell_signals.ipynb): the alpha keeps its own list of
    stocks to hold and says every day, for each one, "buy", "hold" or "sell", so the portfolio only decides how much.

    Every rating day:
      1. sell: a stock on the list is dropped (a FLAT insight, the reason in `tag`) once it has been on the list at least
         `min_hold` calendar days and is no longer in the top `keep` share (or not rated at all). The model forecasts
         21 trading days ahead and its daily rank is noisy (research_02, step 4), so a fresh pick is not sold on a dip;
      2. buy: a stock in the top `top` share joins the list, best-ranked first; with max_names > 0, only while the list
         has fewer than max_names stocks (a stock already on the list is never pushed out by a newcomer);
      3. every stock on the list gets an UP insight (tag "buy" or "hold"), with its rank as `confidence` and
         1 / 60-day volatility as `weight`, lasting `period` days, so a missing rating day does not sell everything.
    stops (research_05): stock -> the day risk management sold it (risk.py, StopLoss). Such a stock leaves the list
    (a FLAT insight) and is not bought again for `cooldown` calendar days; otherwise the list would buy it back the
    next day.
    min_adv (research_06): a stock is bought only if its 60-day median dollar volume (adv_60d) is at least this
    (0 = no limit).
    A stock enters near the top (top 1%) but only needs a top-10% rank to stay: a buffer, so a score moving around one
    line does not make it trade."""

    def __init__(self, top: float = 0.01, keep: float = 0.10, min_hold: int = 30, max_names: int = 0, period: int = 5,
                 stops: dict | None = None, cooldown: int = 30, min_adv: float = 0.0):
        self.top, self.keep, self.min_hold, self.max_names = top, keep, min_hold, max_names
        self.min_adv = min_adv
        self.stops = stops if stops is not None else {}     # filled by risk management (StopLoss)
        self.cooldown = cooldown
        self.period = timedelta(days=period)
        self.since = {}                                # stock -> the rating day it joined the list
        self.last = None

    def update(self, algorithm, data):
        scored = score_today(algorithm, self)
        if scored is None:
            return []
        day, key, score, x = scored
        rank = score.rank(pct=True)                    # 1.0 = the best score of the day's universe
        vol = x["vol_60d"]                             # 60-day volatility, known at the rating day
        out = []
        today = pd.Timestamp(day).date()
        for s, stopped in list(self.stops.items()):   # 0. stocks risk management sold: off the list
            if (today - stopped).days >= self.cooldown:
                del self.stops[s]                      # cooled down: may be bought again
            elif s in self.since:
                out.append(Insight.price(s, self.period, InsightDirection.FLAT, magnitude=_num(score.get(s)),
                                         source_model=key, tag=f"sell: stopped out by risk management on {stopped}"))
                del self.since[s]
        for s, since in list(self.since.items()):     # 1. sell
            age, r = (day - since).days, rank.get(s)
            if age < self.min_hold or (r is not None and r > 1 - self.keep):
                continue                               # too young to judge, or still good enough: hold
            why = "not rated today" if r is None else f"rank fell to the top {1 - r:.0%}, out of the top {self.keep:.0%}"
            out.append(Insight.price(s, self.period, InsightDirection.FLAT, magnitude=_num(score.get(s)),
                                     source_model=key, tag=f"sell: {why} after {age} days"))
            del self.since[s]
        for s in rank[rank > 1 - self.top].sort_values(ascending=False).index:   # 2. buy, best first
            if self.max_names and len(self.since) >= self.max_names:
                break
            if s in self.stops:                        # not while cooling down after a stop
                continue
            if self.min_adv and not (_num(x["adv_60d"].get(s)) or 0) >= self.min_adv:
                continue                               # trades too little (research_06)
            self.since.setdefault(s, day)
        for s, since in self.since.items():           # 3. the list, with what the portfolio needs to size it
            v = vol.get(s)
            out.append(Insight.price(s, self.period, InsightDirection.UP, magnitude=_num(score.get(s)),
                                     confidence=_num(rank.get(s)), weight=1 / v if v is not None and v > 0 else None,
                                     source_model=key, tag="buy" if since == day else f"hold ({(day - since).days} days)"))
        return out


def _num(v) -> float | None:
    """A float, or None for a missing value (a stock on the list that was not rated today)."""
    return float(v) if v is not None and math.isfinite(v) else None
