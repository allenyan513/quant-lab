"""Train the research model of the short-term signal into the official model file (quantlab/models/trained.py).

    data = SS.dataset(store, features=FEATURES)        # official features table (short_v1 originally used the prototype build_dataset + to_production)
    d = data.d
    content = train(d, FEATURES, version="short_v1", meta={...})
    file, sha = save(store.root, "short_v1", content)  # sha goes into MODEL_SHA256 of the model module

Difference from rolling training (short_signal.walk_forward): this trains on **all** days whose answers are already
revealed, with no held-out test year.
So this model's historical performance must not be looked at (it has seen the answers); look at the rolling training
results for performance (notebook 7).

Training data: since 2026-11-22 uses the official features table (short_signal.dataset), the same numbers as live scoring.
short_v1 was trained on the prototype (build_dataset + to_production); notebook 7 measured the difference between the
two; to_production is kept so it can be reproduced.
"""
import pandas as pd

from quantlab.models import trained as _trained

from . import short_signal as SS

PHASES = (0, 1, 2, 3, 4)
RENAME = {"mom_12_1": "momentum_12_1"}


def to_production(d: pd.DataFrame) -> pd.DataFrame:
    """Columns of the research dataset -> column names of the official features table (a few columns added, the original
    ones unchanged)."""
    out = d.copy()
    out["reversal_1m"] = -out["ret_21d"]
    for old, new in RENAME.items():
        out[new] = out[old]
    return out


def train(d: pd.DataFrame, features: list[str], version: str, meta: dict | None = None, phases=PHASES,
          trees: dict | None = None, rounds: int = SS.ROUNDS, train_every: int = SS.TRAIN_EVERY) -> dict:
    """Train one model per way of sampling (phase) and pack them into the content of the model file. d only has rows
    whose answers are revealed (guaranteed by build_dataset)."""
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
