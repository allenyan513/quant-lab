"""版本的成绩：发布出去的评级，等答案揭晓以后和真实的涨跌对一遍（Allen 2026-11-25：后台要看得到每个版本准不准）。

    precompute(conn, store)   每日流水线和 ql versions score 调：把答案刚揭晓的算好存进 version_scores（sql/037）
    summary(rows, horizon)    后台的版本页调：一段日子的关键数、累计 IC、各档收益

一行 = 一个版本、一个评级日、一个期限 h（交易日数，登记表的 score_horizons）：
- 答案：评级日收盘到 h 个交易日后收盘的总收益（全复权，退市后沿用最后一个价），和研究的面板（panel.py）同一个口径。
- rank_ic：名次和真实涨幅的秩相关（Spearman）。1 = 完全一致，0 = 和随机一样，负数 = 反着来。
- grade_ret / beat：各档的平均收益、跑赢 SPY 的比例，外加 all（全部评上级的）。
- live：评级日当天（美东）或之前就发布了，是实时的；false = 事后补的历史（ql versions release、ql grades backfill）。
- in_sample：训练见过的日子（模型模块的 TRAINED_THROUGH），成绩不算数，图上画灰。

这是允许看未来的地方之一（规则 1）：答案要用评级日之后的价格，所以用 DataPortal(store, as_of=None)。
发布出去的评级不会变，价格也只往后加，所以算过的不再算。
"""
import bisect
import json
from datetime import date

import numpy as np
import pandas as pd

from quantlab.core import NY
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.research.grading import newey_west_t
from quantlab.research.panel import BENCHMARK, DAYS_PER_MONTH, MONTHLY_CAP
from quantlab.sweetvaluelab import products as registry

GRADES = ("S", "A", "B", "C", "D")
SEGMENTS = ("all", "history", "live")         # 全部 / 补的历史 / 上线以后


def trained_through(version: str) -> date | None:
    """模型模块里的 TRAINED_THROUGH；QC 时期的老版本（没有模块）和规则模型是 None。"""
    from quantlab import models
    try:
        return getattr(models.get(version), "TRAINED_THROUGH", None)
    except (KeyError, ModuleNotFoundError):
        return None


def _ahead(days: list[date], d: date, h: int) -> date | None:
    """数据里 d 之后第 h 个交易日；数据还没到那天（答案没揭晓）是 None。
    只看数据里有的交易日，不往后推日历：12 个月的期限推出去会超过交易所日历的范围。"""
    i = bisect.bisect_right(days, d) + h - 1
    return days[i] if i < len(days) else None


def due(conn, portal: DataPortal, products=None) -> list[dict]:
    """要算的：登记表里的策略、已经发布了的正式运行（不是测试），每个期限里还没算过、答案已经揭晓的。"""
    products = list(products or registry.keys())
    days = portal.sessions()
    runs = conn.execute("select product, model_version, as_of, published_at from job_runs where published_seq is not null "
                        "and role <> 'test' and product = any(%s) order by as_of", (products,)).fetchall()
    done = {(r["product"], r["model_version"], r["as_of"], r["horizon"]) for r in conn.execute(
        "select product, model_version, as_of, horizon from version_scores where product = any(%s)", (products,))}
    out = []
    for r in runs:
        for h in registry.get(r["product"]).score_horizons:
            if (r["product"], r["model_version"], r["as_of"], h) in done:
                continue
            if _ahead(days, r["as_of"], h):
                out.append({**r, "horizon": h})
    return out


def compute(store: Store, todo: list[dict], rows_of) -> list[dict]:
    """todo（due 的结果）→ 要存的行。rows_of(as_of, version) -> {代码: {grade, rank}}（发布出去的评级）。"""
    if not todo:
        return []
    portal = DataPortal(store, as_of=None)
    graded = {}
    for key in dict.fromkeys((t["as_of"], t["model_version"]) for t in todo):
        rows = rows_of(*key)
        sids = portal.at(key[0]).sids(list(rows))                  # 评级日那天的代码表（和 evaluate.read_grades 一样）
        graded[key] = pd.DataFrame([{"sid": sids[t], "grade": r["grade"], "rank": r["rank"]}
                                    for t, r in rows.items() if t in sids.index and r["grade"]],
                                   columns=["sid", "grade", "rank"])
    spy = int(portal.sids([BENCHMARK])[BENCHMARK])
    need = sorted({int(s) for g in graded.values() for s in g["sid"]} | {spy})
    first = min(t["as_of"] for t in todo)
    px = portal.prices(need, ("close",), first=first, adjust="total")["close"].unstack("sid").sort_index().ffill()
    px.index = pd.to_datetime(px.index)
    days, out = portal.sessions(), []
    for t in todo:
        g = graded[(t["as_of"], t["model_version"])]
        h = t["horizon"]
        ahead = _ahead(days, t["as_of"], h)
        at, later = pd.Timestamp(t["as_of"]), pd.Timestamp(ahead) if ahead else None
        if later is None or at not in px.index or later not in px.index:
            continue
        cap = MONTHLY_CAP * max(1, h / DAYS_PER_MONTH)
        ret_all = (px.loc[later] / px.loc[at] - 1).clip(upper=cap)
        spy_ret = float(ret_all.get(spy, np.nan))
        d = g.assign(ret=g["sid"].map(ret_all)).dropna(subset=["ret"])
        out.append({**{k: t[k] for k in ("product", "model_version", "as_of", "horizon")},
                    **_measure(d, spy_ret),
                    "live": t["published_at"].astimezone(NY).date() <= t["as_of"],
                    "in_sample": bool((tt := trained_through(t["model_version"])) and t["as_of"] <= tt),
                    "spy_ret": spy_ret, "data_version": store.version})
    return out


def _measure(d: pd.DataFrame, spy_ret: float) -> dict:
    """一个评级日：n、rank_ic、各档的平均收益和跑赢 SPY 的比例。d：sid、grade、rank、ret。"""
    if len(d) < 2:
        return {"n": len(d), "rank_ic": None, "grade_ret": {}, "beat": {}}
    ic = (-d["rank"].astype(float)).corr(d["ret"], method="spearman")
    beat = d["ret"] > spy_ret
    by = d.groupby("grade")
    return {"n": len(d), "rank_ic": None if np.isnan(ic) else float(ic),
            "grade_ret": {**{k: float(v) for k, v in by["ret"].mean().items()}, "all": float(d["ret"].mean())},
            "beat": {**{k: float(v) for k, v in beat.groupby(d["grade"]).mean().items()}, "all": float(beat.mean())}}


def save(conn, rows: list[dict]) -> int:
    with conn.cursor() as cur:
        cur.executemany(
            "insert into version_scores (product, model_version, as_of, horizon, live, in_sample, n, rank_ic, grade_ret, "
            "beat, spy_ret, data_version) values (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s) "
            "on conflict do nothing",
            [(r["product"], r["model_version"], r["as_of"], r["horizon"], r["live"], r["in_sample"], r["n"], r["rank_ic"],
              json.dumps(r["grade_ret"]), json.dumps(r["beat"]), r["spy_ret"], r["data_version"]) for r in rows])
    return len(rows)


def precompute(conn, store: Store, products=None) -> int:
    """把答案刚揭晓的都算好存进去。返回存了几行。"""
    from quantlab.sweetvaluelab import store as grade_store
    todo = due(conn, DataPortal(store, as_of=None), products)
    return save(conn, compute(store, todo, lambda as_of, v: grade_store.rows_of(conn, as_of, v)))


def load(conn, product: str, version: str | None = None) -> list[dict]:
    where, args = ["product = %s"], [product]
    if version:
        where.append("model_version = %s")
        args.append(version)
    return conn.execute("select model_version, as_of, horizon, live, in_sample, n, rank_ic, grade_ret, beat, spy_ret "
                        f"from version_scores where {' and '.join(where)} order by as_of", args).fetchall()


# —— 汇总（后台用）——

def _t(x: pd.Series, horizon: int) -> float | None:
    """均值的 Newey-West t。相邻评级日的答案窗口重叠 h−1 天，滞后取 h−1，但不超过样本数的四分之一。"""
    x = x.dropna()
    t = newey_west_t(x, lags=max(1, min(horizon - 1, len(x) // 4))) if len(x) else np.nan
    return None if np.isnan(t) else float(t)


def _num(v) -> float | None:
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)


def summary(rows: list[dict], horizon: int, segment: str = "all", recent: int | None = None) -> dict:
    """一个版本、一个期限的成绩。rows：load 的结果（只要这个版本的）。
    segment：all / history（补的历史）/ live（上线以后）。recent：只看最近几个算数的评级日。
    算数的 = 不是训练见过的日子；累计 IC 的线里训练见过的也画（标 in_sample），但不进关键数。"""
    if segment not in SEGMENTS:
        raise ValueError(f"segment 只能是 {SEGMENTS}")
    rows = [r for r in rows if r["horizon"] == horizon and r["rank_ic"] is not None
            and (segment == "all" or r["live"] == (segment == "live"))]
    counted = [r for r in rows if not r["in_sample"]]
    if recent:
        counted = counted[-recent:]
        rows = [r for r in rows if not r["in_sample"] and r["as_of"] >= counted[0]["as_of"]] if counted else []
    ic = pd.Series([r["rank_ic"] for r in counted], dtype=float)
    spread = pd.Series([r["grade_ret"].get("S", np.nan) - r["grade_ret"].get("D", np.nan) for r in counted], dtype=float)
    beat = pd.Series([r["beat"].get("S", np.nan) - r["beat"].get("all", np.nan) for r in counted], dtype=float)
    cum, points = 0.0, []
    for r in rows:
        cum += r["rank_ic"]
        points.append({"as_of": r["as_of"], "ic": r["rank_ic"], "cum": cum, "in_sample": r["in_sample"], "live": r["live"]})
    grades = {g: _num(pd.Series([r["grade_ret"].get(g) for r in counted], dtype=float).mean())
              for g in (*GRADES, "all")} if counted else {}
    return {"horizon": horizon, "segment": segment, "days": len(counted), "in_sample_days": len(rows) - len(counted),
            "first": counted[0]["as_of"] if counted else None, "last": counted[-1]["as_of"] if counted else None,
            "ic_mean": _num(ic.mean()), "ic_t": _t(ic, horizon), "ic_positive": _num((ic > 0).mean()),
            "spread": _num(spread.mean()), "spread_t": _t(spread, horizon),
            "beat": _num(beat.mean()), "beat_t": _t(beat, horizon), "grades": grades, "points": points}
