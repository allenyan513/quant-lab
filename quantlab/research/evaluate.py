"""评估器：一次回测发出的看法 → evaluation.json。

`ql backtest --evaluate` 在引擎跑完后调 evaluate_run。
引擎把每天发出的看法存在 run_dir/insights/<日期>.json（quantlab/engine/results.py）。
这里把看多（up）的 magnitude 当分数读回来（排名类的策略把模型的分数放在这里，越大越看好），对上面板（panel.load_panel）里的答案，
用尺子（grading.evaluate：按分数分五档）评估，写 run_dir/evaluation.json。没打上分的（flat）算没评上。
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
    """run_dir/insights/*.json → 每天每只看多的股票一行：date、sid、score（= magnitude）。
    没给 magnitude 的看多不算（不知道多看好，排不了名）。"""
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
    """读 run_dir/insights/*.json → 和面板的答案对上 → 写 run_dir/evaluation.json。返回 summary。
    面板（股票池 + 答案）以数据里的 features 表为准；没有分数的行算未评级。"""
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
