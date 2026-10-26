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


def rolling(r: pd.Series, benches: dict[str, pd.Series], window: int = 12) -> pd.DataFrame:
    """Trailing `window`-month figures at each month: return, vol and Sharpe
    (no rf), and the active return and information ratio against each benchmark."""
    out = {"return": (1 + r).rolling(window).apply(np.prod, raw=True) - 1,
           "vol": r.rolling(window).std() * np.sqrt(12)}
    out["Sharpe"] = r.rolling(window).mean() / r.rolling(window).std() * np.sqrt(12)
    for name, b in benches.items():
        act = r - b.reindex(r.index)
        bg = (1 + b.reindex(r.index)).rolling(window).apply(np.prod, raw=True) - 1
        out[f"active vs {name}"] = out["return"] - bg
        out[f"IR vs {name}"] = act.rolling(window).mean() / act.rolling(window).std() * np.sqrt(12)
    return pd.DataFrame(out)


def drawdown(r: pd.Series) -> pd.Series:
    curve = (1 + r).cumprod()
    return curve / curve.cummax() - 1


def confidence(r: pd.Series, benches: dict[str, pd.Series], n: int = 2000, block: int = 3,
               level: float = 0.90) -> pd.DataFrame:
    """Each headline number with a block-bootstrap interval."""
    from qf.analytics.stats import block_bootstrap

    sharpe = lambda v: v.mean() / v.std(ddof=1) * np.sqrt(12)
    stats_ = {"return / year": lambda v: np.prod(1 + v) ** (12 / len(v)) - 1, "Sharpe (no rf)": sharpe,
              "max drawdown": lambda v: max_drawdown(pd.Series(v))}
    rows = {k: (f(r.to_numpy()), *block_bootstrap(r, f, n, block, level)) for k, f in stats_.items()}
    for name, b in benches.items():
        act = (r - b.reindex(r.index)).dropna()
        rows[f"active / month vs {name}"] = (act.mean(), *block_bootstrap(act, np.mean, n, block, level))
        rows[f"info ratio vs {name}"] = (sharpe(act.to_numpy()), *block_bootstrap(act, sharpe, n, block, level))
    out = pd.DataFrame(rows, index=["estimate", "low", "high"]).T
    out.attrs.update(level=level, block=block, n=n)
    return out
