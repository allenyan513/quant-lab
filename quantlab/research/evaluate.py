"""Evaluator: the views emitted by a backtest -> evaluation.json.

`ql backtest run --evaluate` calls evaluate_run after the engine finishes.
The engine stores the views emitted each day in run_dir/insights/<date>.json (quantlab/engine/results.py).
Here the magnitude of a bullish (up) view is read back as the score (ranking-type strategies put the model score here,
larger = more bullish), matched with the answers in the panel (panel.load_panel),
evaluated with the ruler (grading.evaluate: five grades by score), and written to run_dir/evaluation.json. Those without
a score (flat) count as not rated.

evaluate_training: for backtests that trained models inside the strategy (quantlab/engine/training.py), each model's
in-sample score against its out-of-sample score on the short-horizon ruler (daily.py) -> training_evaluation.json.
`ql backtest run` runs it by itself when the run trained a model.
"""
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.data.store import Store

from .experiments import _jsonable
from .grading import evaluate, to_evaluation
from .panel import load_panel


def read_scores(run_dir: Path) -> pd.DataFrame:
    """run_dir/insights/*.json -> one row per bullish stock per day: date, sid, score (= magnitude).
    A bullish view without a magnitude does not count (how bullish is unknown, so it cannot be ranked)."""
    rows = []
    for path in sorted((Path(run_dir) / "insights").glob("*.json")):
        body = json.loads(path.read_text(encoding="utf-8"))
        day = pd.Timestamp(date.fromisoformat(body["as_of"]))
        for i in body["insights"]:
            if i["direction"] == "up" and i.get("magnitude") is not None and i.get("sid") is not None:
                rows.append((day, i["sid"], float(i["magnitude"])))
    out = pd.DataFrame(rows, columns=["date", "sid", "score"])
    out["sid"] = out["sid"].astype("int32")
    return out.drop_duplicates(["date", "sid"], keep="last").reset_index(drop=True)


def evaluate_run(run_dir: Path, store: Store, horizon: int = 12, grid: str = "M") -> dict:
    """Read run_dir/insights/*.json -> match with the panel answers -> write run_dir/evaluation.json. Returns the
    summary.
    The panel (stock pool + answers) is based on the features table in the data; rows without a score count as not
    rated."""
    run_dir = Path(run_dir)
    scores = read_scores(run_dir)
    if scores.empty:
        raise ValueError(f"No UP insights with a score (magnitude) in {run_dir}/insights")
    panel = load_panel(store, horizons=(horizon,), grid=grid, first=scores["date"].min().date(),
                       last=scores["date"].max().date())
    d = panel.merge(scores, on=["date", "sid"], how="left")
    out = to_evaluation(evaluate(d, d["score"], horizon=horizon), grid)
    (run_dir / "evaluation.json").write_text(json.dumps(_jsonable(out), ensure_ascii=False, allow_nan=False))
    return out["summary"]


# -- Models trained inside a backtest (quantlab/engine/training.py) --

TRAINING_FILE = "training_evaluation.json"


def evaluate_training(run_dir: Path, store: Store, min_names: int = 500, project=None) -> dict:
    """In-sample against out-of-sample for each model a backtest trained (run.json "training"), on the short-horizon
    ruler (daily.py: share of the top 10% by score beating that day's median stock, minus 50%, in percentage points).

        in sample       the model re-scores the rows it was trained on (rebuilt with the same features, label, grid,
                        since / every / phase; its .pkl must still be in the run directory and have .predict(x))
        out of sample   the scores the backtest really emitted (UP insights' magnitude) on the days this model was the
                        newest one: from its training day to the next model's
    A large drop from in-sample to out-of-sample = the model memorised its training years instead of learning something
    that carries over. Writes run_dir/training_evaluation.json and returns {"models": [...], "out_of_sample": {...}}.
    project: the strategy folder (default strategies/<run name>), importable while a model is unpickled, since a model
    may be a class defined in the strategy's own files."""
    from quantlab.data.portal import DataPortal
    from quantlab.engine.training import Label, build

    run_dir = Path(run_dir)
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    models = run.get("training") or []
    if not models:
        raise ValueError(f"{run_dir} trained no model (run.json has no \"training\")")
    portal = DataPortal(store)                         # research: evaluating afterwards may see everything
    scores = read_scores(run_dir)
    scores["date"] = pd.to_datetime(scores["date"])
    built: dict[tuple, object] = {}
    rows = []
    for i, m in enumerate(models):
        start = pd.Timestamp(m["trained_on"])
        stop = pd.Timestamp(models[i + 1]["trained_on"]) if i + 1 < len(models) else None
        lab = m.get("label")
        h = int(lab["days"]) if lab else None
        row = {"key": m["key"], "trained_on": m["trained_on"], "first": m.get("first"), "last": m.get("last"),
               "rows": m.get("rows"), "in_sample": None, "in_sample_days": 0, "out_of_sample": None,
               "out_of_sample_days": 0, "note": None}
        if h is None:
            row["note"] = "no training data described (saved without TrainingData)"
            rows.append(row)
            continue
        oos = scores[(scores["date"] >= start) & ((scores["date"] < stop) if stop is not None else True)]
        row["out_of_sample"], row["out_of_sample_days"] = _ruler(oos.set_index(["date", "sid"])["score"], portal, h, min_names)
        pkl = run_dir / "objects" / f"{m['key']}.pkl"
        if not pkl.is_file():
            row["note"] = "model file not here (models stay on the laptop that ran the backtest)"
        else:
            spec = (tuple(m["features"]), lab["kind"], h, m["grid"], m.get("since"), m["every"], m["phase"])
            if spec not in built:
                built[spec] = build(portal, m["features"], Label(lab["kind"], h), m["grid"], m.get("since"),
                                    m["every"], m["phase"])
            data = built[spec]
            x = data.x[data.x.index.get_level_values("date") <= pd.Timestamp(m["last"])]
            pred = _predict(pkl, x, project or run.get("name"))
            if isinstance(pred, str):
                row["note"] = pred
            else:
                row["in_sample"], row["in_sample_days"] = _ruler(pred, portal, h, min_names)
        rows.append(row)
    h_all = next((int(m["label"]["days"]) for m in models if m.get("label")), None)
    overall = {"main": None, "days": 0}
    if h_all is not None and len(scores):
        first_day = pd.Timestamp(models[0]["trained_on"])
        overall["main"], overall["days"] = _ruler(scores[scores["date"] >= first_day].set_index(["date", "sid"])["score"],
                                                  portal, h_all, min_names)
    out = {"models": rows, "out_of_sample": overall,
           "metric": "share of the top 10% by score beating the day's median stock, minus 50% (pp); research/daily.py"}
    (run_dir / TRAINING_FILE).write_text(json.dumps(_jsonable(out), ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _predict(pkl: Path, x: pd.DataFrame, project) -> pd.Series | str:
    """The model's scores on x, or why there are none. The strategy folder is importable meanwhile (engine/api.py)."""
    import contextlib
    import pickle

    from quantlab.engine.api import _Loaded, resolve_project

    try:
        folder = _Loaded(resolve_project(project)) if project else contextlib.nullcontext()
    except FileNotFoundError:
        folder = contextlib.nullcontext()
    with folder:
        try:
            model = pickle.loads(pkl.read_bytes())
        except (ImportError, AttributeError) as e:
            return f"cannot load the model ({e}): in-sample not measured"
        if not hasattr(model, "predict"):
            return f"{type(model).__name__} has no predict(x): in-sample not measured"
        return pd.Series(np.asarray(model.predict(x), dtype=float).ravel(), index=x.index)


def _ruler(score: pd.Series, portal, h: int, min_names: int) -> tuple[float | None, int]:
    """Mean main metric of daily.top_bottom over the rating days of score (index (date, sid)), and how many days counted."""
    from .daily import top_bottom

    if score.empty:
        return None, 0
    signal = score.unstack("sid")
    first, last = signal.index.min().date(), signal.index.max().date()
    px = portal.price_matrix("close", first=first, last=portal.session_offset(last, h), adjust="total").ffill()
    px = px.reindex(columns=px.columns.union(signal.columns))
    signal = signal.reindex(index=px.index, columns=px.columns)
    t = top_bottom(signal, signal.notna(), px, None, h, min_names=min_names)
    if t.empty:
        return None, 0
    return round(float(t["main"].mean()), 2), int(len(t))
