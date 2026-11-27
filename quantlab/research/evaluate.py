"""Evaluator: the views emitted by a backtest -> evaluation.json.

`ql backtest --evaluate` calls evaluate_run after the engine finishes.
The engine stores the views emitted each day in run_dir/insights/<date>.json (quantlab/engine/results.py).
Here the magnitude of a bullish (up) view is read back as the score (ranking-type strategies put the model score here,
larger = more bullish), matched with the answers in the panel (panel.load_panel),
evaluated with the ruler (grading.evaluate: five grades by score), and written to run_dir/evaluation.json. Those without
a score (flat) count as not rated.
"""
import json
from datetime import date
from pathlib import Path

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
