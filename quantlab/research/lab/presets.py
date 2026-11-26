"""消融工具的预设：基准特征、训练目标、树参数、滚动规则。

一个预设有名字、定下来以后不改。要换参数就加一个新预设（比如 binary_v2），旧结果照样能重现、能比较。
命令行里不能临时改参数：消融对比的意义在于"只有新列这一处不同"。
"""
from dataclasses import dataclass, field

# 8 个因子写死在这里，不用 factor_names()：以后登记了新因子，旧预设的基准也不会悄悄变
BASE_8 = ("roic", "earnings_yield", "profit_stability", "gross_profitability", "sue", "momentum_12_1",
          "reversal_1m", "low_volatility")

TREES = {"learning_rate": 0.05, "num_leaves": 15, "min_data_in_leaf": 500, "feature_fraction": 0.8,
         "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 10.0, "verbose": -1, "num_threads": 8}


@dataclass(frozen=True)
class Preset:
    name: str
    description: str
    features: tuple[str, ...]                 # 基准特征（features 表的列，每个评级日内排名次）
    objective: str                            # LightGBM 的训练目标："binary"（答案 = beat_hm）或 "regression"（答案 = 超额收益的名次）
    trees: dict = field(default_factory=lambda: dict(TREES))
    rounds: int = 300
    seeds: tuple[int, ...] = (0, 1, 2)        # 每边训练几次（不同的随机种子），分数取平均
    first_test_year: int = 2012               # 最早的测试年；之前的年份只用来训练
    checkpoints: tuple[int, ...] = (10, 30, 100, 300)   # 学习曲线量哪几个树的棵数

    def params(self, seed: int) -> dict:
        return {**self.trees, "objective": self.objective, "seed": seed}

    def to_dict(self) -> dict:
        """登记实验时记下的样子。"""
        return {"name": self.name, "features": list(self.features), "objective": self.objective, "trees": self.trees,
                "rounds": self.rounds, "seeds": list(self.seeds), "first_test_year": self.first_test_year}


PRESETS: dict[str, Preset] = {
    "binary_v1": Preset(
        name="binary_v1",
        description="The setup of research/01_grades_long/7_ml_classification: same-day ranks of 8 factors, learn whether a stock beats SPY (binary)",
        features=BASE_8,
        objective="binary",
    ),
}


def get(name: str) -> Preset:
    try:
        return PRESETS[name]
    except KeyError:
        raise KeyError(f"No preset {name!r}; available: {sorted(PRESETS)}") from None
