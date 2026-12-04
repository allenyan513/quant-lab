# region imports
from AlgorithmImports import *

# endregion


class Short7d(QCAlgorithm):
    """Short term: how each stock's return over the next 7 trading days ranks within the universe. On each trading
    day, before the open, a trained model scores the universe from the features table and emits insights.

    Insights (emit_insights): one UP per scored stock, with magnitude = the model's score (higher means more likely
    to rank near the top; only the order matters); one FLAT per unscored stock, with tag = the reason.
    Insights last 10 days (about 7 trading days).
    Daily production (live = true in config.json) publishes each day's insights to results/short_7d/<date>.json
    in the bucket (quantlab/live/outputs.py).

    Trading (2026-11-29), so a backtest has equity, orders and statistics: the insights are turned into positions by the
    framework (quantlab/engine/framework.py). It only reads the insights and never changes them, so the published
    daily results stay exactly as before.
      Portfolio   TopRankPortfolioConstructionModel: the `top` highest-scored stocks, equal weight, long only;
                  rebalanced every `every` scoring days (7 trading days)
      Risk        MaximumSecurityWeight(0.10): one stock at most 10%; MaximumDrawdownPercentPerSecurity(0.15):
                  sell a stock that is down 15% from its cost (it can come back at the next rebalance)
      Execution   ImmediateExecutionModel: market orders, filled at the next open with the engine's fees and slippage

    Parameters (defaults in config.json; top and every only in the code, so the published params stay as they are):
      version  model version, quantlab.models.get(version), the file model_<version>.py in this folder; currently short_v1 (trees in <data dir>/models/short_v1/)
      grid     D = every trading day (default); M = only the first trading day of each month (for faster backtests)
      top      how many stocks to hold; default 10
      every    rebalance on every n-th scoring day; default 7 with grid D, 1 with grid M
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
        # Trading: reads the insights, never changes them (see the docstring)
        every = self.get_parameter("every", 7 if self._grid == "D" else 1)
        self.set_portfolio_construction(TopRankPortfolioConstructionModel(self.get_parameter("top", 10), every))
        self.add_risk_management(MaximumSecurityWeight(0.10))
        self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.15))
        self.set_execution(ImmediateExecutionModel())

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
