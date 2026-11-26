"""两边上尺子、配对比较、判定（判定规则 Allen 2026-11-20 确认）。

配对比较：两个模型在同一批评级日上量，每个评级日"加了的主指标 − 基准的主指标"，取平均和 Newey-West t（滞后 = h）。
逐日相减抵消了"那年行情好不好"，所以差值的 t 比两边各自的 t 可信得多。

新列"有用"= 同时满足：
1. 差值的平均 > 0，Newey-West t ≥ 2；
2. 2008–2020 和 2021 起两段的差值都 > 0；
3. 加了以后的模型换档不破护栏（长期 25%，h ≤ 3 个月时 100 / h %）。
"""
from dataclasses import dataclass

import pandas as pd

from .. import grading as G
from .. import short as SH
from ..panel import SPLIT

_YES_NO = {"是": "yes", "否": "no"}            # summarise 里的值（notebook 也在用，键和值不改）→ 显示用
_GUARD = {"正常": "ok", "破了": "broken"}
RULES = ("diff>0,t>=2", "diff>0 in both periods", "grade changes within guardrail")


def guard(horizon: int) -> float:
    """换档的护栏（%）。"""
    return SH.max_changed(horizon) if horizon <= SH.MAX_SHORT else G.MAX_CHANGED


@dataclass
class Comparison:
    horizon: int
    base_ev: dict
    add_ev: dict
    base: dict                    # summarise 的数字
    add: dict
    diff: pd.Series               # 每个评级日：加了的主指标 − 基准的
    diff_mean: float
    diff_t: float
    diff_old: float               # 2008–2020 的平均差值
    diff_new: float               # 2021 起
    rules: dict                   # RULES 的每一条：是否满足
    useful: bool
    short: pd.DataFrame | None    # h ≤ 3 时，两边各自过短期规则的情况

    def table(self) -> pd.DataFrame:
        """基准、加了以后、差值三行的一张表。"""
        cols = ["main", "main_t", "08-20", "21+", "S-D", "changed", "coverage", "过线", "护栏"]
        t = pd.DataFrame({"Baseline": {k: self.base[k] for k in cols}, "Added": {k: self.add[k] for k in cols}}).T
        t.loc["Difference"] = {"main": self.diff_mean, "main_t": self.diff_t, "08-20": self.diff_old, "21+": self.diff_new,
                       "S-D": self.add["S-D"] - self.base["S-D"], "changed": self.add["changed"] - self.base["changed"],
                       "coverage": None, "过线": "useful" if self.useful else "not useful", "护栏": None}
        t["过线"] = t["过线"].replace(_YES_NO)
        t["护栏"] = t["护栏"].replace(_GUARD)
        return t[cols].rename(columns={"过线": "passed", "护栏": "guardrails"})

    def to_dict(self) -> dict:
        return {"horizon": self.horizon, "diff_mean": self.diff_mean, "diff_t": self.diff_t,
                "diff_2008_2020": self.diff_old, "diff_2021": self.diff_new, "rules": self.rules, "useful": self.useful,
                "base": {k: self.base[k] for k in ("main", "main_t", "08-20", "21+", "changed")},
                "add": {k: self.add[k] for k in ("main", "main_t", "08-20", "21+", "changed")}}


def compare(panel: pd.DataFrame, base_score: pd.Series, add_score: pd.Series, horizon: int,
            short_rules: bool = True) -> Comparison:
    """panel：测试期的面板行；两个分数和它同索引。"""
    base_ev = G.evaluate(panel, base_score, horizon=horizon)
    add_ev = G.evaluate(panel, add_score, horizon=horizon)
    base, _ = G.summarise(base_ev)
    add, _ = G.summarise(add_ev)
    diff = (add_ev["main"] - base_ev["main"]).dropna()
    split = pd.Timestamp(SPLIT)
    old, new = diff[diff.index < split].mean(), diff[diff.index >= split].mean()
    mean, t = diff.mean(), G.newey_west_t(diff, horizon)
    rules = {RULES[0]: bool(mean > 0 and t >= 2),
             RULES[1]: bool(old > 0 and new > 0),
             RULES[2]: bool(add["changed"] <= guard(horizon))}
    short = None
    if short_rules and horizon <= SH.MAX_SHORT and "beat_1m" in panel and {"roic", "earnings_yield"} <= set(panel):
        short = short_table(panel, {"Baseline": base_score, "Added": add_score}, {"Baseline": base_ev, "Added": add_ev},
                            horizon)
    return Comparison(horizon, base_ev, add_ev, base, add, diff, float(mean), float(t), float(old), float(new), rules,
                      all(rules.values()), short)


def short_table(panel: pd.DataFrame, scores: dict, evs: dict, horizon: int) -> pd.DataFrame:
    """短期评级的四条规则（quantlab/research/short.py），每个分数一行。"""
    close = SH.closeness_to_v4(panel, pd.DataFrame(scores))
    rows = {}
    for name, s in scores.items():
        r, c = G.summarise(evs[name])
        other = [h for h in SH.HORIZONS if h != horizon]
        others = {h: G.summarise(G.evaluate(panel, s, horizon=h))[0]["main"] for h in other if f"beat_{h}m" in panel}
        rows[name] = {"main": r["main"], "t": r["main_t"],
                      **{f"main {h}m": v for h, v in others.items()},
                      "rank corr with v4": close.loc[name, "rank_corr"], "S also in v4 S (%)": close.loc[name, "S_in_v4_S"],
                      "grade changes (%)": r["changed"],
                      "1 passes": c[G.CHECKS[0]] and c[G.CHECKS[1]],
                      "2 other h>0": any(v > 0 for v in others.values()),
                      "3 unlike v4": bool(close.loc[name, "rank_corr"] <= SH.MAX_RANK_CORR
                                         and close.loc[name, "S_in_v4_S"] <= SH.MAX_S_IN_V4_S),
                      "4 grade changes": r["changed"] <= SH.max_changed(horizon)}
    t = pd.DataFrame(rows).T
    t["candidate"] = t[["1 passes", "2 other h>0", "3 unlike v4", "4 grade changes"]].all(axis=1)
    return t
