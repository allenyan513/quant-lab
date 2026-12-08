"""Step 1 of ensemble_21d_v2, alpha: which stocks to hold, scored by the newest yearly model (ensemble.py)."""
from AlgorithmImports import AlphaModel, Insight, InsightDirection, pd, timedelta
from ensemble import FEATURES


class Ensemble21dAlpha(AlphaModel):
    """Every trading day, score the day's universe with the newest yearly model (ensemble.py: LightGBM + logistic
    regression, trained inside this backtest on answers already known) and emit an UP insight for each stock in the top
    `top` share. Each insight lasts `hold_days` calendar days (about 21 trading days), so a pick is held for about four
    weeks unless it is picked again, which extends it.

    algorithm.features() gives only the newest rating day visible now, and orders fill at the next open: nothing from
    the future is used."""

    def __init__(self, top: float = 0.10, hold_days: int = 30):
        self.top = top
        self.hold = timedelta(days=hold_days)
        self.last = None

    def update(self, algorithm, data):
        if "ensemble" not in algorithm.models:         # a backtest that starts after January: train on its first day
            algorithm.retrain()
            if "ensemble" not in algorithm.models:
                return []                              # no answers known yet to learn from
        x = algorithm.features(names=FEATURES, grid="D")
        if x.empty:
            return []
        day = x["date"].iloc[0]
        if day == self.last:
            return []                                  # no new rating day yet
        self.last = day
        key = algorithm.models.latest_info("ensemble")["key"]
        score = pd.Series(algorithm.models.latest("ensemble").predict(x), index=x.index)
        picks = score[score.rank(pct=True) > 1 - self.top]
        return [Insight.price(s, self.hold, InsightDirection.UP, magnitude=float(v), source_model=key)
                for s, v in picks.items()]
