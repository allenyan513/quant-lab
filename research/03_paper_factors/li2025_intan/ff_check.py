"""论文的回归部分：照论文 2.2 节搭 INTANFT，对 Fama-French 五因子（加动量）回归，看截距（alpha）。

论文（1993–2022）：INTANFT = 0.006 + 0.118·MKTRF + 0.221·SMB − 0.647·HML − 0.633·RMW − 0.004·CMA，
截距 t = 15.17，R² = 0.806。也就是扣掉 FF5 以后每月还有 0.6% 的超额收益。

搭法（论文）：每年 6 月，按 NYSE 市值中位数分大小两组，再按 INTAN 分低 / 中 / 高三组；
INTANFT = (小高 + 大高)/2 − (小低 + 大低)/2，每月一个收益。
我们：每年 7 月第一个交易日分组（用当时可见的 INTAN，D−1 收盘的市值），持有到次年 6 月；
NYSE 中位数用股票池里交易所是 NYSE 的公司（交易所是现在的，不是当时的）；INTAN 按 30% / 70% 分三组；
组内市值加权（FF 的做法），每月按月初市值重新加权。只用平台的股票池（前 3000），论文用的是全部股票。

Fama-French 因子：Ken French 数据库的月度数据，旧项目下载过一份
（legends/quant-lab/data/reference/french_monthly.parquet，单位是百分比，到 2026-08）。只读这个文件，不 import 旧代码。

    QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/ff_check.py \\
        INTAN.parquet FRENCH.parquet OUTDIR
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.core.settings import load
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.research.panel import load_panel

PAPER_END = pd.Timestamp("2023-01-01")
FF = ["Mkt-RF", "SMB", "HML", "RMW", "CMA"]
PAPER = {"const": 0.006, "Mkt-RF": 0.118, "SMB": 0.221, "HML": -0.647, "RMW": -0.633, "CMA": -0.004, "R2": 0.806,
         "const_t": 15.17}


def intanft(d: pd.DataFrame, nyse: set, weight: str = "vw") -> pd.Series:
    """2×3 分组的 INTANFT 月收益，索引是月份（Period M）。"""
    form = d[(d["date"].dt.month == 7) & d["intan"].notna()].copy()
    rows = []
    for date, g in form.groupby("date"):
        cut = g.loc[g["sid"].isin(nyse), "market_cap"].median()
        lo, hi = g["intan"].quantile([0.3, 0.7])
        g = g.assign(size=np.where(g["market_cap"] >= cut, "B", "S"),
                     level=np.select([g["intan"] <= lo, g["intan"] >= hi], ["L", "H"], "M"),
                     year=date.year)
        rows.append(g[["sid", "year", "size", "level"]])
    members = pd.concat(rows)
    x = d.dropna(subset=["ret_1m"]).copy()
    x["year"] = np.where(x["date"].dt.month >= 7, x["date"].dt.year, x["date"].dt.year - 1)    # 7 月到次年 6 月
    x = x.merge(members, on=["sid", "year"])
    x["w"] = x["market_cap"] if weight == "vw" else 1.0
    port = x.groupby(["date", "size", "level"]).apply(
        lambda g: (g["w"] * g["ret_1m"]).sum() / g["w"].sum(), include_groups=False).unstack(["size", "level"])
    f = (port[("S", "H")] + port[("B", "H")]) / 2 - (port[("S", "L")] + port[("B", "L")]) / 2
    f.index = pd.to_datetime(f.index).to_period("M")
    return f.rename("INTANFT")


def ols(y: pd.Series, X: pd.DataFrame, nw_lags: int = 3) -> dict:
    """最小二乘：系数、普通 t、Newey-West t、R²。"""
    Z = np.column_stack([np.ones(len(X)), X.to_numpy()])
    yv = y.to_numpy()
    beta, *_ = np.linalg.lstsq(Z, yv, rcond=None)
    e = yv - Z @ beta
    n, k = Z.shape
    inv = np.linalg.inv(Z.T @ Z)
    se = np.sqrt(np.diag(inv) * (e @ e) / (n - k))
    S = (Z * e[:, None]).T @ (Z * e[:, None])
    for lag in range(1, nw_lags + 1):
        G = (Z[lag:] * e[lag:, None]).T @ (Z[:-lag] * e[:-lag, None])
        S += (1 - lag / (nw_lags + 1)) * (G + G.T)
    nw = np.sqrt(np.diag(inv @ S @ inv))
    names = ["const", *X.columns]
    return {"n": n, "R2": float(1 - (e @ e) / ((yv - yv.mean()) @ (yv - yv.mean()))),
            "coef": dict(zip(names, beta.round(4).tolist(), strict=True)),
            "t": dict(zip(names, (beta / se).round(2).tolist(), strict=True)),
            "t_nw": dict(zip(names, (beta / nw).round(2).tolist(), strict=True)),
            "mean": float(yv.mean())}


def main(src: str, french: str, outdir: str) -> int:
    store = Store(load().data_root)
    portal = DataPortal(store, as_of=None)
    sec = portal.securities()
    nyse = set(sec.index[sec["exchange"] == "NYSE"])
    fac = pd.read_parquet(src, columns=["date", "sid", "intan"])
    fac["date"] = pd.to_datetime(fac["date"])
    d = load_panel(store, horizons=(1,), columns=["market_cap"])
    d["date"] = pd.to_datetime(d["date"])
    d = d.merge(fac, on=["date", "sid"], how="left")

    ff = pd.read_parquet(french)[FF + ["Mom", "RF"]] / 100
    ff.index = pd.to_datetime(ff.index).to_period("M")

    out = {"paper_1993_2022": PAPER}
    for weight in ("vw", "ew"):
        f = intanft(d, nyse, weight)
        j = pd.concat([f, ff], axis=1, join="inner").dropna()
        res = {}
        for name, m in {"全部": slice(None), "2008–2022（和论文重叠）": j.index < PAPER_END.to_period("M"),
                        "2023 起（论文样本外）": j.index >= PAPER_END.to_period("M")}.items():
            jj = j[m]
            res[name] = {"FF5": ols(jj["INTANFT"], jj[FF]), "FF5+Mom": ols(jj["INTANFT"], jj[FF + ["Mom"]]),
                         "months": f"{jj.index[0]}..{jj.index[-1]}"}
        out[weight] = res
        _print(weight, res)
    Path(outdir, "ff_check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def _print(weight: str, res: dict) -> None:
    print(f"\nINTANFT（组内{'市值' if weight == 'vw' else '等'}权）对 FF5 回归。论文 1993–2022：截距 +0.60%/月（t 15.2），"
          f"HML −0.65，RMW −0.63，R² 0.81")
    for name, r in res.items():
        a, b = r["FF5"], r["FF5+Mom"]
        c, t, tn = a["coef"], a["t"], a["t_nw"]
        print(f"  {name}（{r['months']}，{a['n']} 个月）：平均 {a['mean'] * 100:+.2f}%/月；"
              f"截距 {c['const'] * 100:+.2f}%（t {t['const']:+.1f}，NW {tn['const']:+.1f}）；"
              f"HML {c['HML']:+.2f}，RMW {c['RMW']:+.2f}，SMB {c['SMB']:+.2f}，CMA {c['CMA']:+.2f}，R² {a['R2']:.2f}；"
              f"加动量后截距 {b['coef']['const'] * 100:+.2f}%（NW t {b['t_nw']['const']:+.1f}）")


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:4]))
