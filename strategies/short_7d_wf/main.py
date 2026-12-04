# region imports
from AlgorithmImports import *

# endregion


class Short7dWalkForward(QCAlgorithm):
    """short_7d trained inside the backtest (2026-12-02): the reference strategy for training a model in a strategy.

    Every January (and on the first day, if the backtest starts later in the year), before the open, a LightGBM model is trained on the rows whose answers are already known (the rank
    of each stock's next-7-trading-day return within the universe; the newest 7 rating days are left out because
    their answers are not known yet). That model then scores the universe every day of the year. So, unlike short_7d's
    frozen short_v1 (trained once on everything through 2026-11-10), no score here has seen its answer.

    It is the same cut as research's rolling training (walk_forward in research/02_grades_short/short_signal.py, phase 0): the
    scores of a year should match notebook 7's walk-forward scores for that year.

    After the run, `ql backtest` prints each yearly model's in-sample against out-of-sample result
    (quantlab.research.evaluate.evaluate_training); the model files stay in this laptop's run directory.

    Trading is short_7d's: the `top` highest-scored stocks, equal weight, rebalanced every 7 scoring days, one stock at
    most 10%, a stock 15% under its cost is sold. Insights carry the model's key in source_model.
    """

    FEATURES = ["ret_1d", "ret_3d", "ret_5d", "ret_10d", "reversal_1m", "ret_63d", "momentum_12_1", "rsi_14", "rsi_5",
                "ma_20", "ma_50", "ma_200", "high_52w", "range_20d", "vol_20d", "vol_60d", "volume_1d", "volume_5d",
                "down_volume_10d", "roic", "profit_stability", "gross_profitability", "sue", "earnings_yield", "log_cap"]
    TREES = dict(objective="regression", learning_rate=0.05, num_leaves=31, min_data_in_leaf=2000, feature_fraction=0.7,
                 bagging_fraction=0.7, bagging_freq=1, lambda_l2=10.0, verbose=-1, num_threads=8, seed=0)
    ROUNDS = 300
    FIRST = "2008-01-02"           # earliest rating day trained on (research's FIRST)
    EVERY = 5                      # one rating day out of 5: neighbouring days' answers overlap
    PERIOD = timedelta(days=10)

    def initialize(self):
        self.set_start_date(2020, 1, 1)
        self.set_cash(1_000_000)
        spy = self.add_equity("SPY", Resolution.DAILY).symbol
        self.train(self.date_rules.year_start(spy), self.time_rules.at(9, 0), self.retrain)    # runs before rank at 09:00
        self.schedule.on(self.date_rules.every_day(spy), self.time_rules.at(9, 0), self.rank)
        self.set_portfolio_construction(TopRankPortfolioConstructionModel(self.get_parameter("top", 10), 7))
        self.add_risk_management(MaximumSecurityWeight(0.10))
        self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.15))
        self.set_execution(ImmediateExecutionModel())

    def retrain(self):
        import lightgbm as lgb  # a laptop (dev) dependency; this strategy has no daily outputs, so it never runs online

        data = self.training_data(self.FEATURES, Label.forward_rank(7), grid="D", first=self.FIRST, every=self.EVERY)
        model = lgb.train(self.TREES, lgb.Dataset(data.x, data.y), self.ROUNDS)
        key = self.models.save("lgbm", model, data)
        self.log(f"{self.time.date()}: trained {key} on {len(data.y)} rows, rating days {data.first} to {data.last}")

    def rank(self):
        if "lgbm" not in self.models:      # a backtest that starts after January: train on its first day
            self.retrain()
        model = self.models.latest("lgbm")
        key = self.models.latest_info("lgbm")["key"]
        x = self.features(names=self.FEATURES, grid="D")
        as_of = self.time.date()
        if x.empty or x["date"].iloc[0].date() != as_of:
            self.error(f"{as_of}: the features table (grid=D) has no row for this day; no insights today")
            return
        scores = pd.Series(model.predict(x[self.FEATURES].astype("float32")), index=x.index)
        self.emit_insights([Insight.price(s, self.PERIOD, InsightDirection.UP, magnitude=float(v), source_model=key)
                            for s, v in scores.items()])
        self.plot("Insight Count", "Scored", len(scores))
