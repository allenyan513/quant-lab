# region imports
from AlgorithmImports import *

# endregion


class Long12m(QCAlgorithm):
    """Long term: which stocks are most likely to beat SPY over the next 12 months. On each run day, before the
    open, the model scores the universe from the features table and emits insights.

    Insights (emit_insights): one UP per scored stock, with magnitude = the model's score (higher is better; only
    the order matters); one FLAT per unscored stock, with tag = the reason (missing_data, ...). Insights last 365 days.
    The engine writes each day's insights to insights/<date>.json in the run directory. Daily production
    (live = true in config.json) publishes them to results/long_12m/<date>.json in the bucket, for anyone to read
    (quantlab/live/outputs.py). Grading into tiers or promising to beat SPY is up to the reader.

    Trading (2026-11-29), so a backtest has equity, orders and statistics: the insights are turned into positions by the
    framework (quantlab/engine/framework.py). It only reads the insights and never changes them, so the published
    daily results stay exactly as before.
      Portfolio   TopRankPortfolioConstructionModel: the `top` highest-scored stocks, equal weight, long only;
                  rebalanced every `every` scoring days (about a month)
      Risk        MaximumSecurityWeight(0.10): one stock at most 10%; MaximumDrawdownPercentPerSecurity(0.15):
                  sell a stock that is down 15% from its cost (it can come back at the next rebalance)
      Execution   ImmediateExecutionModel: market orders, filled at the next open with the engine's fees and slippage

    Parameters (defaults in config.json; top and every only in the code, so the published params stay as they are):
      version  model version, quantlab.models.get(version), the file model_<version>.py in this folder; currently v5
      grid     M = first trading day of each month (backtest default); D = every day (daily production default)
      top      how many stocks to hold; default 20
      every    rebalance on every n-th scoring day; default 1 with grid M (monthly), 21 with grid D (about monthly)

    The features table is part of the data (ql admin features build); the engine does not compute it mid-backtest.
    If the table has no row for a day, that day logs an error and is skipped.
    """

    PERIOD = timedelta(days=365)

    def initialize(self):
        self.set_start_date(2008, 1, 1)
        self.set_cash(1_000_000)
        self._model = self.model(self.get_parameter("version", "v5"))
        self._grid = self.get_parameter("grid", "D" if self.live_mode else "M")
        if self._grid not in ("M", "D"):
            raise ValueError(f"parameter grid must be M or D, got {self._grid!r}")
        spy = self.add_equity("SPY", Resolution.DAILY).symbol
        days = self.date_rules.every_day(spy) if self._grid == "D" else self.date_rules.month_start(spy)
        self.schedule.on(days, self.time_rules.at(9, 0), self.rank)
        # Trading: reads the insights, never changes them (see the docstring)
        every = self.get_parameter("every", 21 if self._grid == "D" else 1)
        self.set_portfolio_construction(TopRankPortfolioConstructionModel(self.get_parameter("top", 20), every))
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
