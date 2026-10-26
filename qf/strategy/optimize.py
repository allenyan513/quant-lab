"""Portfolio optimiser: from scores to weights under constraints.

    w = optimize(alpha, current=ctx.portfolio, sectors=ctx.sector(sids), betas=beta(ctx, sids),
                 net=0.0, gross=2.0, max_weight=0.02, sector_neutral=True, beta_neutral=True,
                 turnover=0.30, cost=C.rates)

A linear program (scipy's HiGHS): maximise  alpha . w  -  sum(cost_i |w_i - current_i|)

subject to
    sum(w) = net                          0: dollar neutral long-short; 1: fully invested long-only
    sum(|w|) <= gross                     2: 100/100 (the Reg T limit, financing.py)
    |w_i| <= max_weight                   (long-only: 0 <= w_i <= max_weight)
    sum over a sector of (w - bench) = 0  sector_neutral
    sum(beta * (w - bench)) = 0           beta_neutral
    sum(|w - current|) <= 2 * turnover    one-way turnover cap per rebalance

`bench` is what neutrality is measured against: nothing for a long-short
book (each sector nets to zero), the benchmark's weights for a long-only
one. There is no risk model: with a linear objective the solution sits on
the constraints, so max_weight is what keeps it diversified.

If the turnover cap cannot be met together with the other constraints
(e.g. the current book is far from neutral), the cap is dropped for that
rebalance and a warning says so; any other infeasibility is an error.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import linprog

from qf.data.context import Context


def beta(ctx: Context, sids, lookback: int = 252, min_obs: int = 120) -> pd.Series:
    """Each company's beta to the equal-weighted eligible universe over the
    last `lookback` sessions, on the days both have a return (fewer than
    `min_obs` such days: beta 1)."""
    r = ctx.returns(ctx.universe(), lookback=lookback)
    mkt = r.mean(axis=1).to_numpy()[:, None]
    x = r.reindex(columns=pd.Index(sids)).to_numpy()
    ok = ~np.isnan(x) & ~np.isnan(mkt)
    n = ok.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        mx = np.where(ok, x, 0).sum(axis=0) / n
        mm = np.where(ok, mkt, 0).sum(axis=0) / n
        cov = np.where(ok, (x - mx) * (mkt - mm), 0).sum(axis=0)
        var = np.where(ok, (mkt - mm) ** 2, 0).sum(axis=0)
        b = cov / var
    return pd.Series(np.where(n >= min_obs, b, 1.0), index=pd.Index(sids))


def optimize(alpha: pd.Series, current: pd.Series | None = None, *, sectors: pd.Series | None = None,
             betas: pd.Series | None = None, bench: pd.Series | None = None, net: float = 0.0,
             gross: float = 2.0, max_weight: float = 0.02, sector_neutral: bool = False,
             beta_neutral: bool = False, turnover: float | None = None, cost=0.0) -> pd.Series:
    """Weights over alpha's index plus anything currently held (held names
    without an alpha get 0 alpha and can be kept or sold)."""
    alpha = alpha.dropna().astype(float)
    current = (current if current is not None else pd.Series(dtype=float)).astype(float)
    names = alpha.index.union(current.index)
    n = len(names)
    a = alpha.reindex(names).fillna(0.0).to_numpy()
    w0 = current.reindex(names).fillna(0.0).to_numpy()
    b = (bench if bench is not None else pd.Series(dtype=float)).reindex(names).fillna(0.0).to_numpy()
    c = cost.reindex(names).fillna(cost.max()).to_numpy() if isinstance(cost, pd.Series) else np.full(n, float(cost))
    long_only = net > 0 and gross <= net + 1e-12

    # x = [w+, w-, t+, t-]: w = w+ - w-, w - current = t+ - t-
    obj = np.concatenate([-a, a, c, c])
    I = sparse.identity(n, format="csr")
    rows, rhs = [sparse.hstack([I, -I, -I, I])], [w0]

    def on_w(v: np.ndarray):                     # a linear function of w = w+ - w-
        return sparse.csr_matrix(np.concatenate([v, -v, np.zeros(2 * n)])[None, :])

    rows.append(on_w(np.ones(n)))
    rhs.append([net])
    if sector_neutral:
        if sectors is None:
            raise ValueError("sector_neutral needs sectors")
        sec = sectors.reindex(names).fillna("(none)").to_numpy()
        for s_ in pd.unique(sec):
            m = (sec == s_).astype(float)
            rows.append(on_w(m))
            rhs.append([float(m @ b)])
    if beta_neutral:
        if betas is None:
            raise ValueError("beta_neutral needs betas")
        bt = betas.reindex(names).fillna(1.0).to_numpy()
        rows.append(on_w(bt))
        rhs.append([float(bt @ b)])
    A_eq, b_eq = sparse.vstack(rows).tocsr(), np.concatenate([np.atleast_1d(x) for x in rhs])
    gross_row = sparse.csr_matrix(np.concatenate([np.ones(2 * n), np.zeros(2 * n)])[None, :])
    turn_row = sparse.csr_matrix(np.concatenate([np.zeros(2 * n), np.ones(2 * n)])[None, :])
    bounds = [(0, max_weight)] * n + [(0, 0 if long_only else max_weight)] * n + [(0, None)] * (2 * n)

    def solve(cap):
        A_ub = sparse.vstack([gross_row] + ([turn_row] if cap is not None else [])).tocsr()
        b_ub = np.array([gross] + ([2 * cap] if cap is not None else []))
        return linprog(obj, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")

    res = solve(turnover)
    if res.status == 2 and turnover is not None:
        warnings.warn(f"turnover cap {turnover:.0%} is infeasible with the other constraints; dropped this time")
        res = solve(None)
    if res.status != 0:
        raise ValueError(f"optimiser failed: {res.message}")
    w = res.x[:n] - res.x[n:2 * n]
    w[np.abs(w) < 1e-9] = 0.0
    return pd.Series(w, index=names)
