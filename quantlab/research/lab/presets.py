"""Presets of the ablation tool: baseline features, training objective, tree parameters, rolling rules.

A preset has a name and never changes once fixed. To change parameters add a new preset (e.g. binary_v2); old results
can still be reproduced and compared.
Parameters cannot be changed ad hoc on the command line: the point of an ablation comparison is that "only the new
column differs".
"""
from dataclasses import dataclass, field

# The 8 features are hard-coded here, not feature_names(): when new features are registered later, the baseline of old
# presets does not change silently
BASE_8 = ("roic", "earnings_yield", "profit_stability", "gross_profitability", "sue", "momentum_12_1",
          "reversal_1m", "low_volatility")

TREES = {"learning_rate": 0.05, "num_leaves": 15, "min_data_in_leaf": 500, "feature_fraction": 0.8,
         "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 10.0, "verbose": -1, "num_threads": 8}


@dataclass(frozen=True)
class Preset:
    name: str
    description: str
    features: tuple[str, ...]                 # baseline features (columns of the features table, ranked within each rating date)
    objective: str                            # LightGBM objective: "binary" (answer = beat_hm) or "regression" (answer = rank of excess return)
    trees: dict = field(default_factory=lambda: dict(TREES))
    rounds: int = 300
    seeds: tuple[int, ...] = (0, 1, 2)        # how many times each side is trained (different random seeds), scores averaged
    first_test_year: int = 2012               # earliest test year; earlier years are only used for training
    checkpoints: tuple[int, ...] = (10, 30, 100, 300)   # which tree counts the learning curve measures

    def params(self, seed: int) -> dict:
        return {**self.trees, "objective": self.objective, "seed": seed}

    def to_dict(self) -> dict:
        """What is recorded when the experiment is registered."""
        return {"name": self.name, "features": list(self.features), "objective": self.objective, "trees": self.trees,
                "rounds": self.rounds, "seeds": list(self.seeds), "first_test_year": self.first_test_year}


PRESETS: dict[str, Preset] = {
    "binary_v1": Preset(
        name="binary_v1",
        description="The setup of research/01_grades_long/7_ml_classification: same-day ranks of 8 features, learn whether a stock beats SPY (binary)",
        features=BASE_8,
        objective="binary",
    ),
}


def get(name: str) -> Preset:
    try:
        return PRESETS[name]
    except KeyError:
        raise KeyError(f"No preset {name!r}; available: {sorted(PRESETS)}") from None
