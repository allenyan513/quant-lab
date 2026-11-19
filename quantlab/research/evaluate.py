"""评估器（M2 文档 6.4 节）：一次回测存下的评级 → evaluation.json（契约 K12）。

M5 的回测任务、M3 的 `ql backtest --evaluate` 在引擎跑完后调 evaluate_run。
回测把每个评级日的评级内容存在 run_dir/grades/<日期>.json（schema 2，和发布到网站的格式一样）。
这里把它们读回来：代码按那一天的代码表对回 sid，对上面板（panel.load_panel）里的答案，
用尺子（grading.evaluate_grades）评估，写 run_dir/evaluation.json。
"""
import json
from datetime import date
from pathlib import Path

import pandas as pd

from quantlab.contracts.grades import GRADES
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

from .experiments import _jsonable
from .grading import evaluate_grades, to_evaluation
from .panel import load_panel


def read_grades(run_dir: Path, store: Store) -> pd.DataFrame:
    """run_dir/grades/*.json → 每个评级日每只股票一行：date、sid、symbol、grade（0 = S … 4 = D，空 = 未评级）。
    代码用评级日那一天（看得到的是前一个交易日为止）的代码表对回 sid；对不上的丢掉。"""
    portal = DataPortal(store)
    rows = []
    for path in sorted((Path(run_dir) / "grades").glob("*.json")):
        body = json.loads(path.read_text())
        day = date.fromisoformat(body["as_of"])
        tickers = [g["ticker"] for g in body["grades"]]
        sid = portal.at(day).sids(tickers)
        for g in body["grades"]:
            rows.append((pd.Timestamp(day), sid.get(g["ticker"]), g["ticker"],
                         GRADES.index(g["grade"]) if g.get("grade") else None))
    out = pd.DataFrame(rows, columns=["date", "sid", "symbol", "grade"])
    out = out.dropna(subset=["sid"])
    out["sid"] = out["sid"].astype("int32")
    out["grade"] = out["grade"].astype("float64")
    return out.reset_index(drop=True)


def evaluate_run(run_dir: Path, store: Store, horizon: int = 12, grid: str = "M") -> dict:
    """读 run_dir/grades/*.json → 和面板的答案对上 → 写 run_dir/evaluation.json。返回 summary。
    面板（股票池 + 答案）以数据里的 features 表为准；回测给了档位的行按档位算，没给的算未评级。"""
    run_dir = Path(run_dir)
    grades = read_grades(run_dir, store)
    if grades.empty:
        raise ValueError(f"{run_dir}/grades 里没有评级")
    panel = load_panel(store, horizons=(horizon,), grid=grid, first=grades["date"].min().date(),
                       last=grades["date"].max().date())
    d = panel.merge(grades[["date", "sid", "grade"]], on=["date", "sid"], how="left")
    out = to_evaluation(evaluate_grades(d, d["grade"], horizon), grid)
    (run_dir / "evaluation.json").write_text(json.dumps(_jsonable(out), ensure_ascii=False, allow_nan=False))
    return out["summary"]
