"""短期评级的附加规则（M2 文档 6.3 节；PRD 7.2 节最后一行）。从
legends/qc-lab/quantconnect/00_research/02_grades_short/short_ruler.py 搬，逻辑不变。

短期评级：S = 未来 h 个月最可能跑赢 SPY 的 10%，股票池、答案、分档、主指标、过线规则都和长期评级一样
（grading.py，evaluate(..., horizon=h)）。短期自己的是"选 h"的规则，在任何结果出来之前定下（2026-11-13）。
一个因子（或模型）在 h 上是候选，要同时满足：
1. 在 h 上过线：主指标 > 0、Newey-West t ≥ 2（滞后 = h）、两段都 > 0；
2. 曲线说得通：在另一个 h 上主指标也 > 0（不是孤零零的一个尖）；
3. 不是长期评级换个名字：和长期主模型分数的秩相关（按评级日平均）≤ 0.5，并且它的 S 里至多 1/3 也在长期主模型的 S 里；
4. 一个档位至少要撑得住它承诺的时间：每个评级日换档的比例 ≤ 100 / h %（1 个月时不起作用）；
5. 有几个候选时：h 最长的优先，再比 t。
没有候选：就不出短期评级。

h 只量 1 个月和 3 个月（Allen，2026-11-13）。
和旧代码的差别：长期主模型从 v2 换成 v4（定义相同，数据换成 FMP）；month 换成 date，ticker 换成 symbol。
"""
import pandas as pd

from .grading import assign_grades

HORIZONS = (1, 3)
MAX_SHORT = 3
MAX_RANK_CORR = 0.5               # 规则 3
MAX_S_IN_V4_S = 100 / 3           # 规则 3：它的 S 里也在 v4 的 S 里的比例（%）


def max_changed(h: int) -> float:
    """规则 4：h 个月时，每个评级日最多可以有多少公司（%）换档。"""
    return 100 / h


def v4_score(u: pd.DataFrame) -> pd.Series:
    """面板上的 v4 分数（quantlab/models/long_v4.py 的定义，按评级日分组算）：ROIC 和盈利收益率在当天的
    百分位取平均；没有 ROIC 的不评级。"""
    pct = u[["roic", "earnings_yield"]].groupby(u["date"]).rank(pct=True)
    return pct.mean(axis=1).where(u["roic"].notna())


def closeness_to_v4(u: pd.DataFrame, f: pd.DataFrame) -> pd.DataFrame:
    """规则 3 要的数，f 的每一列（和 u 的行对齐的分数）一行，按评级日平均：
    rank_corr = 和 v4 分数的 Spearman 相关；S_in_v4_S = 它的 S 里也在 v4 的 S 里的比例（%，随机分档是 10）；
    S_in_v4_SA = 也在 v4 的 S 或 A 里的比例（随机是 30）。这是分数本身的性质，和 h 无关。"""
    v4 = v4_score(u)
    g_v4 = assign_grades(u, v4)
    out = {}
    for name in f.columns:
        g = assign_grades(u, f[name])
        x = pd.DataFrame({"date": u["date"], "a": f[name], "b": v4, "g": g, "g2": g_v4})
        both = x.dropna(subset=["a", "b"])
        r = both[["a", "b"]].groupby(both["date"]).rank()                    # Spearman = 秩上的 Pearson
        rc = r.groupby(both["date"]).apply(lambda t: t["a"].corr(t["b"]))
        s = x[x["g"] == 0]
        out[name] = {"rank_corr": rc.mean(),
                     "S_in_v4_S": (s["g2"] == 0).groupby(s["date"]).mean().mean() * 100,
                     "S_in_v4_SA": (s["g2"] <= 1).groupby(s["date"]).mean().mean() * 100}
    return pd.DataFrame(out).T.loc[list(f.columns)]


def candidates(res: pd.DataFrame, overlap: pd.DataFrame, horizons=HORIZONS) -> pd.DataFrame:
    """规则 1–4，每个因子 × 每个 h ≤ 3 一行。res：每个因子、每个 h 一行，有 summarise 的列，加上 factor、horizon、
    passed（布尔）；overlap：closeness_to_v4 的结果。返回按因子排序的表。"""
    horizons = tuple(horizons)
    main_grid = res.pivot(index="factor", columns="horizon", values="main")
    rows = []
    for _, r in res[res["horizon"] <= MAX_SHORT].iterrows():
        name, h = r["factor"], r["horizon"]
        i = horizons.index(h)
        neighbours = [horizons[j] for j in (i - 1, i + 1) if 0 <= j < len(horizons)]
        rules = {"1_过线": bool(r["passed"]),
                 "2_另一个h>0": any(main_grid.loc[name, n] > 0 for n in neighbours),
                 "3_不像v4": bool(overlap.loc[name, "rank_corr"] <= MAX_RANK_CORR
                                 and overlap.loc[name, "S_in_v4_S"] <= MAX_S_IN_V4_S),
                 "4_换档<=100/h": bool(r["changed"] <= max_changed(h))}
        rows.append({"factor": name, "horizon": h, "main": r["main"], "t": r["main_t"], "changed": r["changed"],
                     **rules, "candidate": all(rules.values())})
    return pd.DataFrame(rows).sort_values(["factor", "horizon"])


def choose(cand: pd.DataFrame) -> pd.DataFrame:
    """规则 5：候选按好坏排（h 长的在前，再比 t）；空表 = 没有短期评级。"""
    return cand[cand["candidate"]].sort_values(["horizon", "t"], ascending=[False, False])
