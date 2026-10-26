"""Honest t-statistics (P8 / P9): neighbouring months are not independent."""

from __future__ import annotations

import numpy as np
import pandas as pd


def newey_west_se(x: pd.Series, lags: int = 3) -> float:
    """Standard error of the mean, Newey-West (1987):
        var = gamma_0 + 2 * sum_{l=1..L} (1 - l / (L + 1)) * gamma_l,  se = sqrt(var / T)"""
    v = pd.Series(x).dropna().to_numpy(dtype=float)
    T = len(v)
    if T < 2:
        return float("nan")
    d = v - v.mean()
    var = d @ d / T
    for lag in range(1, min(lags, T - 1) + 1):
        var += 2 * (1 - lag / (lags + 1)) * (d[lag:] @ d[:-lag] / T)
    return float(np.sqrt(var / T))


def nw_t(x: pd.Series, lags: int = 3) -> float:
    se = newey_west_se(x, lags)
    return float(pd.Series(x).mean() / se) if se and np.isfinite(se) else float("nan")


def hac_ols(y: pd.Series, X: pd.DataFrame, lags: int = 3) -> pd.DataFrame:
    """OLS with Newey-West standard errors (P9). attrs['R2'] holds R-squared."""
    j = pd.concat([y.rename("_y"), X], axis=1).dropna()
    yv, Xc = j["_y"].to_numpy(), np.column_stack([np.ones(len(j)), j[X.columns].to_numpy()])
    beta, *_ = np.linalg.lstsq(Xc, yv, rcond=None)
    u = yv - Xc @ beta
    T = len(yv)
    xu = Xc * u[:, None]
    S = xu.T @ xu / T
    for lag in range(1, lags + 1):
        g = xu[lag:].T @ xu[:-lag] / T
        S += (1 - lag / (lags + 1)) * (g + g.T)
    inv = np.linalg.inv(Xc.T @ Xc / T)
    se = np.sqrt(np.diag(inv @ S @ inv / T))
    out = pd.DataFrame({"coef": beta, "NW t": beta / se}, index=["alpha", *X.columns])
    out.attrs["R2"] = 1 - (u @ u) / ((yv - yv.mean()) @ (yv - yv.mean()))
    out.attrs["months"] = T
    return out
