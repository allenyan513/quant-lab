"""Portfolio building blocks: scores -> which companies -> weights."""

from __future__ import annotations

import pandas as pd

from qf.strategy.signals import group_rank


def top_fraction(scores: pd.Series, fraction: float, within: pd.Series | None = None,
                 min_group: int = 10) -> pd.Index:
    """The best `fraction` of each group: rank > 1 - fraction, as P9/P10's
    fifths (ceil(rank * 5) == 5)."""
    r = group_rank(scores.dropna(), within, min_group)
    return r.index[(r > 1 - fraction).to_numpy()]


def top_k(scores: pd.Series, k: int) -> pd.Index:
    return scores.dropna().sort_values(ascending=False).index[:k]


def equal_weight(sids) -> pd.Series:
    sids = pd.Index(sids)
    return pd.Series(1.0 / len(sids), index=sids) if len(sids) else pd.Series(dtype=float)


def cap_weight(sids, mcap: pd.Series) -> pd.Series:
    m = mcap.reindex(pd.Index(sids)).dropna()
    m = m[m > 0]
    return m / m.sum() if len(m) else pd.Series(dtype=float)


def max_weight(weights: pd.Series, cap: float) -> pd.Series:
    """No single holding above `cap`; the excess goes to the others pro rata."""
    w = weights / weights.sum()
    if cap * len(w) < 1:
        raise ValueError(f"cap {cap} is impossible with {len(w)} holdings")
    for _ in range(100):
        over = w > cap + 1e-12
        if not over.any():
            break
        excess = (w[over] - cap).sum()
        w[over] = cap
        w[~over] += excess * w[~over] / w[~over].sum()
    return w


def long_short(scores: pd.Series, fraction: float, within: pd.Series | None = None,
               min_group: int = 10) -> pd.Series:
    """Equal-weighted 100/100: long the best `fraction` (of each group), short
    the worst; each side sums to 1 (gross 2, net 0)."""
    r = group_rank(scores.dropna(), within, min_group)
    longs, shorts = r.index[(r > 1 - fraction).to_numpy()], r.index[(r <= fraction).to_numpy()]
    if not len(longs) or not len(shorts):
        return pd.Series(dtype=float)
    return pd.concat([equal_weight(longs), -equal_weight(shorts)])
