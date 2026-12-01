"""Reading Fama-French factors and regression: how much is left of a return series after removing the FF factors
(alpha), and the coefficient on each factor.

    from quantlab.research.ff import ff_factors, alpha
    f = ff_factors(store)                          # monthly, latest version per month
    r = alpha(monthly_long_short, f, model="ff5")  # {"alpha": …, "t": {...}, "t_nw": {...}, "coef": {...}, "r2": …}

The data is the ff_factors table (Ken French's data library). This table is invisible to algorithms (visible=False) and
DataPortal cannot read it,
so this uses Store.read directly. Only in research and evaluation; features and models must not use it (CLAUDE.md rule
1).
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
    """Fama-French factors, indexed by date (month end for monthly), columns mkt_rf, smb, hml, rmw, cma, mom, rf
    (decimals).
    Takes the latest version for each date; if known_by is given, takes the latest version already known at the close of
    that day (French rewrites history every year,
    use it to reproduce "the version used at the time")."""
    where, params = "freq = ?", [freq]
    if known_by is not None:
        where += " and known_date <= ?"
        params.append(known_by)
    x = store.read("ff_factors", where=where, params=params)
    x = x.sort_values("version").drop_duplicates("date", keep="last").sort_values("date")
    return x.set_index(pd.DatetimeIndex(x["date"], name="date"))[["mkt_rf", "smb", "hml", "rmw", "cma", "mom", "rf"]]


def alpha(returns: pd.Series, factors: pd.DataFrame, model: str = "ff5", subtract_rf: bool = False,
          nw_lags: int = 3) -> dict:
    """Ordinary least squares of returns on the FF factors: returns = alpha + sum(b * factor) + e.
    returns: a series of returns (decimals) indexed by date. Monthly aligns with factors by year-month (month start or
    end both work), daily aligns by date.
    subtract_rf: pass True when returns is a long-only portfolio, to subtract the risk-free rate first; not needed for
    long-short portfolios (already excess returns).
    Returns alpha, the coefficients coef, the ordinary t, the Newey-West t (lag nw_lags), r2, n, and which months were
    used first / last."""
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
