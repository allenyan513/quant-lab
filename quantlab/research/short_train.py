"""把短期信号的研究模型训练成正式的模型文件（quantlab/models/_trained.py）。

    data = SS.dataset(store, features=FEATURES)        # 正式的因子表（short_v1 当初用的是原型 build_dataset + to_production）
    d = data.d
    content = train(d, FEATURES, version="short_v1", meta={...})
    file, sha = save(store.root, "short_v1", content)  # sha 写进模型模块的 MODEL_SHA256

和滚动训练（short_signal.walk_forward）的差别：这里用**全部**答案已经揭晓的日子训练，没有留出来的测试年。
所以这个模型在历史上的成绩不能看（它见过答案）；成绩看滚动训练的结果（7 号 notebook）。

训练数据：2026-11-22 起用正式的因子表（short_signal.dataset），和线上打分同一份数。
short_v1 是用原型（build_dataset + to_production）训练的，两边的差别 7 号 notebook 量过；to_production 留着让它能重现。
"""
import pandas as pd

from quantlab.models import _trained

from . import short_signal as SS

PHASES = (0, 1, 2, 3, 4)
RENAME = {"mom_12_1": "momentum_12_1"}


def to_production(d: pd.DataFrame) -> pd.DataFrame:
    """研究数据集的列 → 正式因子表的列名（多加几列，原来的不动）。"""
    out = d.copy()
    out["reversal_1m"] = -out["ret_21d"]
    for old, new in RENAME.items():
        out[new] = out[old]
    return out


def train(d: pd.DataFrame, features: list[str], version: str, meta: dict | None = None, phases=PHASES,
          trees: dict | None = None, rounds: int = SS.ROUNDS, train_every: int = SS.TRAIN_EVERY) -> dict:
    """每个取法（phase）训练一个模型，打包成模型文件的内容。d 里只有答案已经揭晓的行（build_dataset 保证）。"""
    import lightgbm as lgb

    params = trees or SS.TREES
    dumps = []
    for phase in phases:
        rows = d["dn"] % train_every == phase
        if not rows.any():
            raise ValueError(f"Phase {phase} has no training data")
        booster = lgb.train(params, lgb.Dataset(d.loc[rows, features], d.loc[rows, "y"]), rounds)
        dumps.append(booster.dump_model())
    info = {"trees": params, "rounds": rounds, "train_every": train_every, "phases": list(phases),
            "rows": int(len(d)), "first_date": str(d["date"].min().date()), "last_date": str(d["date"].max().date()),
            **(meta or {})}
    return _trained.pack(version, features, dumps, info)


save = _trained.save
