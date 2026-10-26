"""The numbers every run reports, from monthly net returns."""

from __future__ import annotations

import numpy as np
import pandas as pd

from qf.analytics.stats import hac_ols, nw_t

FACTORS = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom"]


def annual(r: pd.Series) -> float:
    return float((1 + r).prod() ** (12 / len(r)) - 1) if len(r) else float("nan")


def max_drawdown(r: pd.Series) -> float:
    curve = (1 + r).cumprod()
    return float((curve / curve.cummax() - 1).min())


def summary(r: pd.Series) -> dict:
    """One return series: growth, risk, drawdown."""
    return {"months": len(r), "return / year": annual(r), "vol / year": float(r.std() * np.sqrt(12)),
            "Sharpe (no rf)": float(r.mean() / r.std() * np.sqrt(12)), "max drawdown": max_drawdown(r),
            "best month": float(r.max()), "worst month": float(r.min())}


def versus(r: pd.Series, bench: pd.Series) -> dict:
    """Active return against one benchmark (P10.5's table)."""
    act = (r - bench.reindex(r.index)).dropna()
    return {"strategy / year": annual(r.loc[act.index]), "benchmark / year": annual(bench.loc[act.index]),
            "active / month": float(act.mean()), "NW t": nw_t(act), "info ratio": float(act.mean() / act.std() * np.sqrt(12)),
            "months ahead": float((act > 0).mean())}


def by_year(r: pd.Series, benches: dict[str, pd.Series]) -> pd.DataFrame:
    yr = r.groupby(r.index.year).apply(lambda s: (1 + s).prod() - 1).rename("strategy")
    out = [yr]
    for name, b in benches.items():
        b = b.reindex(r.index)
        out.append(b.groupby(b.index.year).apply(lambda s: (1 + s).prod() - 1).rename(name))
    t = pd.concat(out, axis=1)
    t["months"] = r.groupby(r.index.year).size()
    return t


def factor_regression(active: pd.Series, french: pd.DataFrame) -> pd.DataFrame:
    """Active return on Fama-French 5 + momentum (French's data is in %)."""
    f = french.set_index("month")[FACTORS] / 100
    return hac_ols(active, f.reindex(active.index))
