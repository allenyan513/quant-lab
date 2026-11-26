"""Fama-French 因子的读取和回归：一串收益扣掉 FF 因子以后还剩多少（alpha），各因子的系数是多少。

    from quantlab.research.ff import ff_factors, alpha
    f = ff_factors(store)                          # 月度，每个月取最新版本
    r = alpha(monthly_long_short, f, model="ff5")  # {"alpha": …, "t": {...}, "t_nw": {...}, "coef": {...}, "r2": …}

数据是 ff_factors 表（Ken French 数据库）。这张表对算法不可见（visible=False），DataPortal 读不到，
所以这里直接用 Store.read。只在研究和评估里用；因子和模型不能用它（CLAUDE.md 规则 1）。
"""
from datetime import date

import numpy as np
import pandas as pd

from quantlab.data.store import Store

MODELS = {
    "capm": ["mkt_rf"],
    "ff3": ["mkt_rf", "smb", "hml"],
    "ff5": ["mkt_rf", "smb", "hml", "rmw", "cma"],
    "ff5_mom": ["mkt_rf", "smb", "hml", "rmw", "cma", "mom"],
}


def ff_factors(store: Store, freq: str = "M", known_by: date | None = None) -> pd.DataFrame:
    """Fama-French 因子，行索引是日期（月度是月末），列 mkt_rf、smb、hml、rmw、cma、mom、rf（小数）。
    每个日期取最新的版本；known_by 给了，就取那天收盘时已经可知的最新版本（French 每年会改写历史，
    要复现"当时用的那一版"时用它）。"""
    where, params = "freq = ?", [freq]
    if known_by is not None:
        where += " and known_date <= ?"
        params.append(known_by)
    x = store.read("ff_factors", where=where, params=params)
    x = x.sort_values("version").drop_duplicates("date", keep="last").sort_values("date")
    return x.set_index(pd.DatetimeIndex(x["date"], name="date"))[["mkt_rf", "smb", "hml", "rmw", "cma", "mom", "rf"]]


def alpha(returns: pd.Series, factors: pd.DataFrame, model: str = "ff5", subtract_rf: bool = False,
          nw_lags: int = 3) -> dict:
    """returns 对 FF 因子做最小二乘：returns = alpha + Σ b·因子 + e。
    returns：一串收益（小数），索引是日期。月度时按"年月"和 factors 对齐（月初、月末都行），日度按日期对齐。
    subtract_rf：returns 是只做多的组合时传 True，先减无风险利率；多空组合（自己就是超额收益）不用。
    返回 alpha、各项系数 coef、普通 t、Newey-West t（滞后 nw_lags）、r2、n、用了哪几个月 first / last。"""
    cols = MODELS[model]
    monthly = _is_monthly(factors.index)
    key = _month_key if monthly else (lambda idx: pd.DatetimeIndex(idx).normalize())
    y = pd.Series(returns.to_numpy(float), index=key(returns.index), name="y")
    f = factors.set_axis(key(factors.index))
    j = pd.concat([y, f], axis=1, join="inner").dropna(subset=["y", *cols])
    if subtract_rf:
        j["y"] = j["y"] - j["rf"]
    if len(j) <= len(cols) + 1:
        raise ValueError(f"Only {len(j)} observations after alignment: not enough for a regression")
    X = np.column_stack([np.ones(len(j)), j[cols].to_numpy(float)])
    yv = j["y"].to_numpy(float)
    beta, *_ = np.linalg.lstsq(X, yv, rcond=None)
    e = yv - X @ beta
    n, k = X.shape
    inv = np.linalg.inv(X.T @ X)
    se = np.sqrt(np.diag(inv) * (e @ e) / (n - k))
    S = (X * e[:, None]).T @ (X * e[:, None])
    for lag in range(1, nw_lags + 1):
        G = (X[lag:] * e[lag:, None]).T @ (X[:-lag] * e[:-lag, None])
        S += (1 - lag / (nw_lags + 1)) * (G + G.T)
    se_nw = np.sqrt(np.diag(inv @ S @ inv))
    names = ["alpha", *cols]
    return {"alpha": float(beta[0]), "coef": dict(zip(names, beta.tolist(), strict=True)),
            "t": dict(zip(names, (beta / se).tolist(), strict=True)),
            "t_nw": dict(zip(names, (beta / se_nw).tolist(), strict=True)),
            "r2": float(1 - (e @ e) / ((yv - yv.mean()) @ (yv - yv.mean()))), "n": int(n),
            "first": str(j.index.min()), "last": str(j.index.max()), "model": model}


def _is_monthly(idx) -> bool:
    d = pd.DatetimeIndex(idx)
    return len(d) > 1 and pd.Series(d).diff().dt.days.median() > 20


def _month_key(idx) -> pd.PeriodIndex:
    return pd.PeriodIndex(pd.DatetimeIndex(idx), freq="M") if not isinstance(idx, pd.PeriodIndex) else idx
