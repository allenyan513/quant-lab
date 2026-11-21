"""滚动训练（docs/research-ablation.md 第 4 节）。从 research/01_grades_long/5–7 的 notebook 里提出来，加了种子平均。

- 特征：股票自己的列每个评级日内排名次（0–1，缺失仍是空）；市场序列（同一天大家一样）原值放进去。
- 每个测试年 Y 训练一次：只用"答案在 Y 年开始之前已经揭晓"的评级日，也就是评级日 < Y 年 1 月 1 日 − h 个月。
- 每个测试年按预设的每个种子各训练一个模型，分数取平均。

需要 lightgbm（开发依赖），所以只在用到时导入。
"""
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .presets import Preset


@dataclass
class Fit:
    score: pd.Series              # 测试期每一行的分数（种子平均），索引和面板一致
    importance: pd.DataFrame      # 行：测试年；列：特征；值：重要性（gain）占当年合计的 %，种子平均
    curve: pd.DataFrame           # 学习曲线：year、trees、seen（训练用过的日子）、unseen（没见过的那一年），主指标百分点
    models: list                  # 最后一个测试年的模型（每个种子一个），画偏依赖图用
    last_train: pd.DataFrame      # 最后一个测试年的训练特征（画偏依赖图时抽样用）


def design(panel: pd.DataFrame, stock: Sequence[str], market: Sequence[str] = ()) -> pd.DataFrame:
    """模型的输入：股票的列在每个评级日内排名次，市场序列原值。列的顺序 = stock + market。"""
    x = panel.groupby("date")[list(stock)].rank(pct=True) if stock else pd.DataFrame(index=panel.index)
    for name in market:
        x[name] = panel[name].astype("float64")
    return x[list(stock) + list(market)]


def answer(panel: pd.DataFrame, preset: Preset, horizon: int) -> pd.Series:
    if preset.objective == "binary":
        return panel[f"beat_{horizon}m"]
    if preset.objective == "regression":
        return panel.groupby("date")[f"excess_{horizon}m"].rank(pct=True)
    raise ValueError(f"不支持的训练目标 {preset.objective!r}")


def split(dates: pd.Series, year: int, horizon: int) -> tuple[pd.Series, pd.Series]:
    """(训练行, 测试行)：给 year 年打分，训练只用评级日 < year 年 1 月 1 日 − horizon 个月的行。"""
    cutoff = pd.Timestamp(year, 1, 1) - pd.DateOffset(months=horizon)
    return dates < cutoff, dates.dt.year == year


def scoring_years(panel: pd.DataFrame, preset: Preset) -> list[int]:
    return list(range(preset.first_test_year, int(panel["date"].dt.year.max()) + 1))


def top_minus_base(score, beat, dates) -> float:
    """每个评级日：分数前 10% 跑赢的比例 − 当天全部的；按评级日平均（百分点）。和主指标同一个意思，学习曲线用。"""
    t = pd.DataFrame({"s": np.asarray(score), "b": np.asarray(beat), "date": np.asarray(dates)}).dropna()
    if t.empty:
        return np.nan
    t["top"] = t.groupby("date")["s"].rank(pct=True, ascending=False) <= 0.1
    return float((t[t["top"]].groupby("date")["b"].mean() - t.groupby("date")["b"].mean()).mean() * 100)


def walk_forward(panel: pd.DataFrame, x: pd.DataFrame, preset: Preset, horizon: int, *, curve: bool = True) -> Fit:
    """panel：按 (date, sid) 排好的面板，有 beat_hm / excess_hm。x：design() 的结果，和 panel 同索引。"""
    import lightgbm as lgb

    y = answer(panel, preset, horizon)
    beat = panel[f"beat_{horizon}m"]
    dates = panel["date"]
    has_answer = y.notna()
    score = pd.Series(np.nan, index=panel.index)
    importance, points, models, last_train = {}, [], [], None
    for year in scoring_years(panel, preset):
        train, test = split(dates, year, horizon)
        train &= has_answer
        if not test.any() or train.sum() < 1000:
            continue
        preds, gains, models = [], [], []
        seen = {k: [] for k in preset.checkpoints} if curve else {}
        unseen = {k: [] for k in preset.checkpoints} if curve else {}
        for seed in preset.seeds:
            b = lgb.train(preset.params(seed), lgb.Dataset(x[train], y[train]), preset.rounds)
            preds.append(b.predict(x[test]))
            gains.append(b.feature_importance("gain"))
            models.append(b)
            for k in seen:
                seen[k].append(b.predict(x[train], num_iteration=k))
                unseen[k].append(b.predict(x[test], num_iteration=k))
        score[test] = np.mean(preds, axis=0)
        g = np.mean(gains, axis=0)
        importance[year] = pd.Series(g / g.sum() * 100 if g.sum() > 0 else g, index=x.columns)
        for k in seen:
            points.append({"year": year, "trees": k,
                           "seen": top_minus_base(np.mean(seen[k], axis=0), beat[train], dates[train]),
                           "unseen": top_minus_base(np.mean(unseen[k], axis=0), beat[test], dates[test])})
        last_train = x[train]
    return Fit(score=score, importance=pd.DataFrame(importance).T, curve=pd.DataFrame(points), models=models,
               last_train=last_train if last_train is not None else x.iloc[:0])


def partial_dependence(models, sample: pd.DataFrame, column: str, grid=None) -> pd.Series:
    """偏依赖：把 sample 里所有行的 column 改成 grid 上的每个值，看平均分数（种子平均）怎么变。相对平均值。"""
    if grid is None:
        lo, hi = sample[column].quantile([0.02, 0.98])
        grid = np.linspace(lo, hi, 25)
    out = []
    for v in grid:
        s = sample.copy()
        s[column] = v
        out.append(np.mean([m.predict(s) for m in models]))
    out = pd.Series(out, index=grid)
    return out - out.mean()
