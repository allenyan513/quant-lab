# region imports
from AlgorithmImports import *

# endregion


class Short7d(QCAlgorithm):
    """Short term: how each stock's return over the next 7 trading days ranks within the universe. On each trading
    day, before the open, a trained model scores the universe from the features table and emits insights.
    It places no orders.

    Insights (emit_insights): one UP per scored stock, with magnitude = the model's score (higher means more likely
    to rank near the top; only the order matters); one FLAT per unscored stock, with tag = the reason.
    Insights last 10 days (about 7 trading days).
    Daily production (live = true in config.json) publishes each day's insights to results/short_7d/<date>.json
    in the bucket (quantlab/outputs.py).

    Parameters (defaults in config.json):
      version  model version, quantlab.models.get(version); currently short_v1 (trees in <data dir>/models/short_v1/)
      grid     D = every trading day (default); M = only the first trading day of each month (for faster backtests)
    """

    PERIOD = timedelta(days=10)

    def initialize(self):
        self.set_start_date(2020, 1, 1)
        self.set_cash(1_000_000)
        self._model = self.model(self.get_parameter("version", "short_v1"))
        self._grid = self.get_parameter("grid", "D")
        if self._grid not in ("M", "D"):
            raise ValueError(f"parameter grid must be M or D, got {self._grid!r}")
        spy = self.add_equity("SPY", Resolution.DAILY).symbol
        days = self.date_rules.every_day(spy) if self._grid == "D" else self.date_rules.month_start(spy)
        self.schedule.on(days, self.time_rules.at(9, 0), self.rank)

    def rank(self):
        as_of = self.time.date()
        x = self.features(names=self._model.FEATURES, grid=self._grid)   # indexed by Symbol; only stocks in the universe
        if x.empty or x["date"].iloc[0].date() != as_of:
            self.error(f"{as_of}: the features table (grid={self._grid}) has no row for this day; no insights today")
            return
        symbols = {s.id.sid: s for s in x.index}
        scores, reasons = self._model.score(x.set_axis(list(symbols)))
        scores = scores.dropna()
        version = self._model.VERSION
        insights = [Insight.price(symbols[sid], self.PERIOD, InsightDirection.UP, magnitude=float(v),
                                  source_model=version) for sid, v in scores.items()]
        insights += [Insight.price(s, self.PERIOD, InsightDirection.FLAT, source_model=version,
                                   tag=reasons.get(sid) or "no_score")
                     for sid, s in symbols.items() if sid not in scores.index]
        self.emit_insights(insights)
        self.set_runtime_statistic("Last Day", str(as_of))
        self.plot("Insight Count", "Scored", len(scores))
        self.log(f"{as_of} {version}: universe {len(symbols)}, scored {len(scores)}")
