"""Li (2025) 的无形投资强度 INTAN（公式见同目录的 paper.yaml）。

    INTAN = (研发 + SG&A 里"投资"的部分) / 平均总资产
    SG&A 里"投资"的部分 = SGA/avgTA 对 [1, Revenue/avgTA, 收入下降, 亏损] 按行业回归的残差

两套实现：
- compute_items + intan_from_items：向量化，正式用。
- reference：逐家公司、逐个行业循环的笨办法，只用来对答案（check_formula.py）。两套代码不共用任何计算。

读数据只通过 DataPortal（compute）。这里不碰未来：每个评级日用 portal.at(D)，只看 D−1 收盘为止可见的报表。
"""
from datetime import date

import numpy as np
import pandas as pd

from quantlab.data.portal import DataPortal
from quantlab.factors.registry import MAX_STMT_AGE, QUARTER_GAP_DAYS, Inputs
from quantlab.factors.universe import universe

ITEMS = ["rd_expense", "sga_expense", "revenue", "net_income", "total_assets"]
N_QUARTERS = 8          # 收入同比要前后两个 TTM，四个季度前的总资产也要用
MIN_GROUP = 15          # 一个行业至少几家公司才单独回归；不够退到 sector
WINSOR = (0.01, 0.99)
RATIOS = ["sga_ta", "rev_ta", "rd_ta"]


def compute_items(x: Inputs) -> pd.DataFrame:
    """每家公司的原始科目（TTM）。行索引 sid（对齐 x.base）。8 个季度不连续、或财报太旧的整行为空。"""
    ok = x.consecutive(N_QUARTERS) & (x.age_days() <= MAX_STMT_AGE)
    rd = x.quarters("rd_expense", N_QUARTERS).fillna(0.0)               # 研发缺失按 0（论文）
    rev = x.quarters("revenue", N_QUARTERS)
    out = pd.DataFrame({
        "rd": rd[[0, 1, 2, 3]].sum(axis=1),
        "sga": x.quarters("sga_expense", 4).sum(axis=1, min_count=4),   # SG&A 缺一期就算不出（论文：删掉）
        "rev": rev[[0, 1, 2, 3]].sum(axis=1, min_count=4),
        "rev_prev": rev[[4, 5, 6, 7]].sum(axis=1, min_count=4),
        "ni": x.quarters("net_income", 4).sum(axis=1, min_count=4),
        "ta0": x.item("total_assets", 0),
        "ta4": x.item("total_assets", 4),
    }, index=x.base.index)
    return out.where(ok, axis=0)


def intan_from_items(items: pd.DataFrame, industry: pd.Series, sector: pd.Series) -> pd.DataFrame:
    """由原始科目算 INTAN 和两个简化版。返回列：intan、intan_raw（不做回归：(研发 + 全部 SG&A)/平均总资产）、
    rd_only（研发/平均总资产）、sga_invest（回归残差）、group（用的是哪个回归：industry / sector）。"""
    d = items.copy()
    d["avg_ta"] = (d["ta0"] + d["ta4"]) / 2
    d = d[(d["avg_ta"] > 0) & d[["sga", "rev", "rev_prev", "ni"]].notna().all(axis=1)].copy()
    d["sga_ta"] = d["sga"] / d["avg_ta"]
    d["rev_ta"] = d["rev"] / d["avg_ta"]
    d["rd_ta"] = d["rd"] / d["avg_ta"]
    lo, hi = d[RATIOS].quantile(WINSOR[0]), d[RATIOS].quantile(WINSOR[1])
    d[RATIOS] = d[RATIOS].clip(lo, hi, axis=1)
    d["dec"] = (d["rev"] < d["rev_prev"]).astype(float)
    d["loss"] = (d["ni"] < 0).astype(float)
    d["industry"] = industry.reindex(d.index)
    d["sector"] = sector.reindex(d.index)

    resid = pd.Series(np.nan, index=d.index)
    group = pd.Series(None, index=d.index, dtype="object")
    big_ind = d.groupby("industry")["sga_ta"].transform("size") >= MIN_GROUP
    for _name, g in d[big_ind & d["industry"].notna()].groupby("industry"):
        resid[g.index] = _ols_resid(g)
        group[g.index] = "industry"
    left = resid.isna() & d["sector"].notna()
    for _name, g in d[d["sector"].notna()].groupby("sector"):            # sector 回归用这个 sector 的全部公司
        need = g.index[left[g.index]]
        if len(need) and len(g) >= MIN_GROUP:
            resid[need] = _ols_resid(g, need)
            group[need] = "sector"

    out = pd.DataFrame(index=items.index)
    out["sga_invest"] = resid
    out["intan"] = d["rd_ta"] + resid
    out["intan_raw"] = d["rd_ta"] + d["sga_ta"]
    out["rd_only"] = d["rd_ta"]
    out["group"] = group
    return out


def _ols_resid(g: pd.DataFrame, only=None) -> pd.Series:
    """g 上做最小二乘，返回 only 这些行（默认全部）的残差。"""
    X = np.column_stack([np.ones(len(g)), g["rev_ta"], g["dec"], g["loss"]])
    beta, *_ = np.linalg.lstsq(X, g["sga_ta"].to_numpy(), rcond=None)
    r = pd.Series(g["sga_ta"].to_numpy() - X @ beta, index=g.index)
    return r if only is None else r[only]


def compute(portal: DataPortal, on: date) -> pd.DataFrame:
    """评级日 on 的 INTAN：universe() 的全部候选，加上 intan、intan_raw、rd_only、sga_invest、group、sector。"""
    p = portal.at(on)
    base = universe(p, on)
    q = p.statements(base.index, "Q", last=N_QUARTERS, columns=ITEMS)
    x = Inputs(on, base, q)
    sec = p.sectors(base.index).reindex(base.index)
    out = intan_from_items(compute_items(x), sec["industry"], sec["sector"])
    res = base.join(out)
    res["sector"] = sec["sector"]
    res["date"] = pd.Timestamp(on)
    return res.rename_axis("sid").reset_index()


# ---------------------------------------------------------------------------------------------------------
# 笨办法：只用来对答案


def reference(q_long: pd.DataFrame, on: date, sids, industry: dict, sector: dict) -> dict:
    """逐家公司算原始科目，逐个行业解正规方程。q_long 是 statements() 那样的长表。返回 {sid: intan}。"""
    rows = {}
    for sid in sids:
        f = q_long[q_long["sid"] == sid].sort_values("q")
        if len(f) < N_QUARTERS or list(f["q"])[:N_QUARTERS] != list(range(N_QUARTERS)):
            continue
        f = f.iloc[:N_QUARTERS]
        ends = list(pd.to_datetime(f["period_end"]))
        if any(not (QUARTER_GAP_DAYS[0] <= (ends[k] - ends[k + 1]).days <= QUARTER_GAP_DAYS[1])
               for k in range(N_QUARTERS - 1)):
            continue
        if (pd.Timestamp(on) - ends[0]).days > MAX_STMT_AGE:
            continue
        v = {c: list(f[c]) for c in ITEMS}
        if any(pd.isna(a) for a in v["sga_expense"][:4] + v["revenue"] + v["net_income"][:4]):
            continue
        ta0, ta4 = v["total_assets"][0], v["total_assets"][4]
        if pd.isna(ta0) or pd.isna(ta4) or (ta0 + ta4) / 2 <= 0:
            continue
        avg = (ta0 + ta4) / 2
        rd = sum(0.0 if pd.isna(a) else a for a in v["rd_expense"][:4])
        rev = sum(v["revenue"][:4])
        rows[sid] = {"sga_ta": sum(v["sga_expense"][:4]) / avg, "rev_ta": rev / avg, "rd_ta": rd / avg,
                     "dec": 1.0 if rev < sum(v["revenue"][4:8]) else 0.0,
                     "loss": 1.0 if sum(v["net_income"][:4]) < 0 else 0.0}
    for c in RATIOS:                                                   # 截尾：线性插值的分位数
        vals = np.array([r[c] for r in rows.values()])
        lo, hi = np.percentile(vals, 100 * WINSOR[0]), np.percentile(vals, 100 * WINSOR[1])
        for r in rows.values():
            r[c] = min(max(r[c], lo), hi)

    def fit(members):
        X = np.array([[1.0, rows[s]["rev_ta"], rows[s]["dec"], rows[s]["loss"]] for s in members])
        y = np.array([rows[s]["sga_ta"] for s in members])
        beta = np.linalg.solve(X.T @ X, X.T @ y)                          # 正规方程（和 lstsq 不同的解法）
        return {s: rows[s]["sga_ta"] - X[i] @ beta for i, s in enumerate(members)}

    out = {}
    by_ind: dict = {}
    for s in rows:
        if industry.get(s) is not None:
            by_ind.setdefault(industry[s], []).append(s)
    for members in by_ind.values():
        if len(members) >= MIN_GROUP:
            for s, r in fit(members).items():
                out[s] = rows[s]["rd_ta"] + r
    by_sec: dict = {}
    for s in rows:
        if sector.get(s) is not None:
            by_sec.setdefault(sector[s], []).append(s)
    for members in by_sec.values():
        if len(members) >= MIN_GROUP:
            res = fit(members)
            for s in members:
                if s not in out:
                    out[s] = rows[s]["rd_ta"] + res[s]
    return out
