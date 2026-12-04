"""Train-only preprocessing and chronological news ablation; no trading claims.

Ridge regression is deliberately small and deterministic (numpy only). Existing
grading metrics are for monthly stock tiers; these diagnostics are for numeric
open-to-open predictions. Portfolio returns must later use the trading engine.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .news_signal import MARKET_FEATURES, NEWS_FEATURES


@dataclass(frozen=True)
class Split:
    validation_start: str
    test_start: str

    def masks(self, panel: pd.DataFrame, horizon: int) -> dict[str, pd.Series]:
        validation, test = pd.Timestamp(self.validation_start), pd.Timestamp(self.test_start)
        if validation >= test:
            raise ValueError("validation_start must precede test_start")
        dates, exits = pd.to_datetime(panel["date"]), pd.to_datetime(panel[f"exit_{horizon}d"])
        answered = np.isfinite(panel[f"return_{horizon}d"]) & exits.notna()
        return {
            "train": answered & (dates < validation) & (exits < validation),
            "validation": answered & (dates >= validation) & (dates < test) & (exits < test),
            "test": answered & (dates >= test),
        }


@dataclass
class Ridge:
    columns: tuple[str, ...]
    mean: np.ndarray
    scale: np.ndarray
    coefficients: np.ndarray
    intercept: float

    @classmethod
    def fit(cls, x: pd.DataFrame, y: pd.Series, alpha: float = 10.0) -> Ridge:
        if not np.isfinite(alpha) or alpha <= 0:
            raise ValueError("alpha must be finite and positive")
        if len(x) != len(y) or len(x) < 2 or not np.isfinite(np.asarray(y, dtype=float)).all():
            raise ValueError("Training requires at least two aligned rows and finite labels")
        values = x.to_numpy(dtype=float)
        values = np.where(np.isfinite(values), values, np.nan)
        counts = np.isfinite(values).sum(axis=0)
        mean = np.nansum(values, axis=0) / np.maximum(counts, 1)
        filled = np.where(np.isfinite(values), values, mean)
        scale = filled.std(axis=0)
        scale = np.where(scale > 1e-12, scale, 1.0)
        z = (filled - mean) / scale
        intercept = float(np.mean(y))
        coefficients = np.linalg.solve(z.T @ z + alpha * np.eye(z.shape[1]),
                                       z.T @ (np.asarray(y) - intercept))
        return cls(tuple(x.columns), mean, scale, coefficients, intercept)

    def predict(self, x: pd.DataFrame) -> np.ndarray:
        values = x[list(self.columns)].to_numpy(dtype=float)
        filled = np.where(np.isfinite(values), values, self.mean)
        return ((filled - self.mean) / self.scale) @ self.coefficients + self.intercept

    def to_dict(self) -> dict:
        return {"columns": list(self.columns), "mean": self.mean.tolist(), "scale": self.scale.tolist(),
                "coefficients": self.coefficients.tolist(), "intercept": self.intercept}


def diagnostics(y, prediction, dates) -> dict:
    """Prediction diagnostics only: errors, signs, and daily cross-sectional rank IC.

    Dates and horizons overlap: no row-independent t-test or significance claim.
    Returns are fractions (0.01 = 1%). These are not after-cost portfolio returns.
    """
    frame = pd.DataFrame({"y": np.asarray(y), "p": np.asarray(prediction), "date": np.asarray(dates)})
    if frame.empty:
        raise ValueError("No labeled rows to evaluate")
    correlations = []
    for _, group in frame.groupby("date"):
        if len(group) >= 3 and group.y.nunique() > 1 and group.p.nunique() > 1:
            ranks = group[["y", "p"]].rank()
            correlations.append(float(ranks.y.corr(ranks.p)))
    return {"rows": len(frame), "sessions": int(frame.date.nunique()),
            "mae": float(np.mean(np.abs(frame.y - frame.p))),
            "direction_accuracy": float(np.mean(np.sign(frame.y) == np.sign(frame.p))),
            "daily_rank_ic": float(np.mean(correlations)) if correlations else None}


def compare(panel: pd.DataFrame, split: Split, horizons=(1, 3, 5), alpha=10.0, evaluate_test=False,
            market_features=MARKET_FEATURES) -> tuple[dict, pd.DataFrame, dict]:
    """Fit two models on identical training rows. The test is sealed by default.

    No fit or prediction sees test features/labels unless evaluate_test=True.
    Validation is used only for diagnostics; no implicit refit or tuning.
    """
    reports, predictions, artifacts = {}, [], {}
    for horizon in horizons:
        masks = split.masks(panel, horizon)
        if masks["train"].sum() < 2 or not masks["validation"].any():
            raise ValueError(f"Horizon {horizon}: need training and validation labels after boundary purging")
        target = f"return_{horizon}d"
        train = panel.loc[masks["train"]]
        dates = pd.to_datetime(panel["date"])
        boundaries = {"train": dates < pd.Timestamp(split.validation_start),
                      "validation": (dates >= pd.Timestamp(split.validation_start)) & (dates < pd.Timestamp(split.test_start)),
                      "test": dates >= pd.Timestamp(split.test_start)}
        coverage = {name: {"candidate_rows": int(candidate.sum()), "usable_rows": int(masks[name].sum()),
                           "missing_label_rows": int((candidate & panel[target].isna()).sum())}
                    for name, candidate in boundaries.items() if name != "test" or evaluate_test}
        excluded = sum(value["candidate_rows"] - value["usable_rows"] for value in coverage.values())
        reports[str(horizon)] = {"train_rows": len(train), "purged_or_unlabeled_rows": excluded,
                                 "coverage": coverage, "models": {}}
        for name, columns in {"market_only": tuple(market_features), "market_plus_news": (*market_features, *NEWS_FEATURES)}.items():
            model = Ridge.fit(train[list(columns)], train[target], alpha)
            artifacts[f"{name}_{horizon}d"] = model.to_dict()
            scores = {}
            for partition in ("validation", "test") if evaluate_test else ("validation",):
                rows = panel.loc[masks[partition]]
                if rows.empty:
                    raise ValueError(f"Horizon {horizon}: no labels in {partition}")
                predicted = model.predict(rows[list(columns)])
                scores[partition] = diagnostics(rows[target], predicted, rows["date"])
                pred = rows[["date", "sid", target]].rename(columns={target: "actual_return"}).copy()
                pred["prediction"], pred["partition"], pred["model"], pred["horizon"] = predicted, partition, name, horizon
                predictions.append(pred)
            reports[str(horizon)]["models"][name] = scores
    return {"split": {"validation_start": split.validation_start, "test_start": split.test_start},
            "test_evaluated": bool(evaluate_test), "alpha": alpha, "market_features": list(market_features), "horizons": reports,
            "units": "returns are fractions; these are prediction diagnostics, not portfolio returns"}, pd.concat(predictions, ignore_index=True), artifacts
