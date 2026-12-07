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

Train a version (the owner trains production with ~/.config/quantlab/prod.env, so the file goes into the bucket; on a laptop it stays local):

    uv run python research/02_grades_short/short_train.py short_v1

The model file is <data dir>/models/<version>/model.json.gz; its sha256 goes into MODEL_SHA256 of
strategies/short_7d/model_<version>.py. Until 2026-12-03 this was the command `ql study short-train`.
"""
import argparse
import sys

import pandas as pd
import short_signal as SS

from quantlab.models import trained as _trained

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
            "rows": len(d), "first_date": str(d["date"].min().date()), "last_date": str(d["date"].max().date()),
            **(meta or {})}
    return _trained.pack(version, features, dumps, info)


save = _trained.save


def main(argv=None) -> int:
    """Train the production model file of a version on all days whose answers are known, register it as a study (short_train)."""
    p = argparse.ArgumentParser(description="Train the production model file of the short-term signal")
    p.add_argument("version", help="Model version, e.g. short_v1 (its file must exist: strategies/<name>/model_<version>.py)")
    args = p.parse_args(argv)

    from quantlab import models
    from quantlab.core import settings as settings_mod
    from quantlab.data import mirror
    from quantlab.data.store import Store
    from quantlab.research import experiments

    settings = settings_mod.load()
    mirror.ensure_fresh(settings)
    model = models.get(args.version)
    store = Store(settings.data_root)
    params = {"version": args.version, "features": model.FEATURES, "horizon_days": model.HORIZON_DAYS,
              "trees": SS.TREES, "rounds": SS.ROUNDS, "train_every": SS.TRAIN_EVERY, "phases": list(PHASES)}
    with experiments.study("short_train", params, store=store, settings=settings) as run:
        data = SS.dataset(store, horizon=model.HORIZON_DAYS, features=model.FEATURES)   # official features table: the same numbers as live scoring
        content = train(data.d, model.FEATURES, args.version,
                        {"data_version": store.version, "code_version": settings.code_version,
                         "horizon_days": model.HORIZON_DAYS, "run_id": run.run_id})
        file, sha = save(store.root, args.version, content)
        mirror.upload(settings, file.parent)       # when this machine holds a copy of the bucket, the model file goes straight into the master copy (live scoring reads it from the bucket)
        run.summary = {"sha256": sha, "rows": content["meta"]["rows"], "last_date": content["meta"]["last_date"]}
    print(f"Model file: {file}\nsha256: {sha}\nTrained through {content['meta']['last_date']}, {content['meta']['rows']:,} rows")
    if sha != getattr(model, "MODEL_SHA256", None):
        print(f"Set MODEL_SHA256 in {model.__file__} to the value above", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
