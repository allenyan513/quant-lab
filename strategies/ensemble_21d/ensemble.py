"""The yearly model of ensemble_21d: LightGBM and logistic regression, five samplings (phases) of each, one score.

Trained inside the backtest by main.py (Ensemble21d.retrain), saved with self.models.save, so ql backtest can re-score
its training rows afterwards (evaluate_training calls predict on the raw features, indexed by date and sid).
"""
import numpy as np
import pandas as pd

FEATURES = ["ret_1d", "ret_3d", "ret_5d", "ret_10d", "reversal_1m", "ret_63d", "momentum_12_1", "rsi_14", "rsi_5",
            "ma_20", "ma_50", "ma_200", "high_52w", "range_20d", "vol_20d", "vol_60d", "volume_1d", "volume_5d",
            "down_volume_10d", "roic", "profit_stability", "gross_profitability", "sue", "earnings_yield", "log_cap"]
LOGIT_FEATURES = ["rsi_14", "momentum_12_1", "vol_20d", "volume_5d", "roic", "ret_1d", "profit_stability",
                  "gross_profitability", "sue", "log_cap"]
# Tree settings: deliberately the same values as short_v1 / short_7d_wf, so the comparison with them is about the
# horizon, the yearly retraining and the ensemble, not about tuning
TREES = dict(objective="regression", learning_rate=0.05, num_leaves=31, min_data_in_leaf=2000, feature_fraction=0.7,
             bagging_fraction=0.7, bagging_freq=1, lambda_l2=10.0, verbose=-1, num_threads=8, seed=0)
ROUNDS = 300
C = 0.1                        # logistic regression: strength of the L2 penalty (smaller = stronger)


def _days(x: pd.DataFrame):
    """What to rank within: the date level of the index, the date column, or (one day) everything."""
    if "date" in (x.index.names or []):
        return x.index.get_level_values("date")
    if "date" in x.columns:
        return x["date"].to_numpy()
    return np.zeros(len(x))


def day_ranks(x: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Each feature turned into its rank (0 to 1) among the day's stocks; a missing value is the middle (0.5)."""
    return x[cols].groupby(_days(x)).rank(pct=True).fillna(0.5).astype("float32")


class Ensemble:
    """lgbm: LightGBM on the 25 features as they are, target = the day's rank of the 21-day return (regression).
    logit: logistic regression on 10 features turned into day ranks, target = return above the day's median.
    Each is trained once per phase (one rating day in five, phase 0..4); predict averages the phases of each model,
    then the ensemble score is the average of the two models' day ranks (0 to 1, higher = better)."""

    def __init__(self):
        self.lgbm, self.logit = [], []

    def fit_phase(self, x: pd.DataFrame, y: pd.Series) -> None:
        import lightgbm as lgb  # laptop (dev) dependencies: this strategy only runs in backtests
        from sklearn.linear_model import LogisticRegression

        self.lgbm.append(lgb.train(TREES, lgb.Dataset(x[FEATURES], y), ROUNDS))
        self.logit.append(LogisticRegression(C=C, max_iter=500).fit(day_ranks(x, LOGIT_FEATURES), (y > 0.5).astype(int)))

    def parts(self, x: pd.DataFrame) -> pd.DataFrame:
        """The two models' scores, each averaged over its phases."""
        raw = x[FEATURES].astype("float32")
        ranked = day_ranks(x, LOGIT_FEATURES)
        return pd.DataFrame({"lgbm": np.mean([m.predict(raw) for m in self.lgbm], axis=0),
                             "logit": np.mean([m.predict_proba(ranked)[:, 1] for m in self.logit], axis=0)},
                            index=x.index)

    def predict(self, x: pd.DataFrame) -> np.ndarray:
        p = self.parts(x)
        by = p.groupby(_days(x))
        return ((by["lgbm"].rank(pct=True) + by["logit"].rank(pct=True)) / 2).to_numpy()
