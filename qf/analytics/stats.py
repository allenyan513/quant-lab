"""Honest t-statistics (P8 / P9): neighbouring months are not independent."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats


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


# -- Many trials (Bailey & Lopez de Prado 2014) ---------------------------------
EULER = 0.5772156649015329


def sharpe_moments(r: pd.Series) -> dict:
    """Per-period Sharpe (no rf), its sample size, skewness and kurtosis
    (not excess: a normal distribution has 3)."""
    v = pd.Series(r).dropna().to_numpy(dtype=float)
    sd = v.std(ddof=1) if len(v) > 1 else float("nan")
    return {"sharpe": float(v.mean() / sd) if sd else float("nan"), "n": int(len(v)),
            "skew": float(stats.skew(v)) if len(v) > 2 else 0.0,
            "kurtosis": float(stats.kurtosis(v, fisher=False)) if len(v) > 3 else 3.0}


def probabilistic_sharpe(sharpe: float, n: int, skew: float = 0.0, kurtosis: float = 3.0,
                         benchmark: float = 0.0) -> float:
    """P(true Sharpe > benchmark) given an estimate from n periods, allowing
    for fat tails and skew (all per period, not annualised):
        PSR = Phi((SR - SR*) sqrt(n - 1) / sqrt(1 - skew SR + (kurt - 1) / 4 SR^2))"""
    if n < 2 or not np.isfinite(sharpe):
        return float("nan")
    denom = 1 - skew * sharpe + (kurtosis - 1) / 4 * sharpe ** 2
    return float(stats.norm.cdf((sharpe - benchmark) * np.sqrt(n - 1) / np.sqrt(max(denom, 1e-12))))


def expected_max_sharpe(trials: int, variance: float) -> float:
    """The best Sharpe you expect from `trials` independent tries with no
    skill at all, when their Sharpes vary with `variance` (per period):
        SR0 = sqrt(V) ((1 - g) Phi^-1(1 - 1/N) + g Phi^-1(1 - 1/(N e))),  g = Euler's constant"""
    if trials < 2 or not variance > 0:
        return 0.0
    z = stats.norm.ppf
    return float(np.sqrt(variance) * ((1 - EULER) * z(1 - 1 / trials) + EULER * z(1 - 1 / (trials * np.e))))


def deflated_sharpe(sharpe: float, n: int, trial_sharpes, skew: float = 0.0, kurtosis: float = 3.0) -> dict:
    """The probabilistic Sharpe against the best of N luck-only trials,
    N and the variance taken from every trial's Sharpe (this one included)."""
    s = np.asarray([x for x in trial_sharpes if np.isfinite(x)], dtype=float)
    var = float(s.var(ddof=1)) if len(s) > 1 else 0.0
    sr0 = expected_max_sharpe(len(s), var)
    return {"trials": int(len(s)), "trial variance": var, "SR0": sr0,
            "PSR": probabilistic_sharpe(sharpe, n, skew, kurtosis),
            "DSR": probabilistic_sharpe(sharpe, n, skew, kurtosis, benchmark=sr0)}


def block_bootstrap(x: pd.Series, stat, n: int = 2000, block: int = 3, level: float = 0.90,
                    seed: int = 0) -> tuple[float, float]:
    """Confidence interval for stat(x) by the circular block bootstrap:
    resample runs of `block` neighbouring months, so a calm or a wild
    stretch stays together (months are not independent - P8)."""
    v = pd.Series(x).dropna().to_numpy(dtype=float)
    T = len(v)
    if T < 2 * block:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    k = int(np.ceil(T / block))
    starts = rng.integers(0, T, size=(n, k))
    idx = ((starts[:, :, None] + np.arange(block)) % T).reshape(n, -1)[:, :T]
    draws = np.array([stat(v[i]) for i in idx])
    a = (1 - level) / 2
    return float(np.nanquantile(draws, a)), float(np.nanquantile(draws, 1 - a))
