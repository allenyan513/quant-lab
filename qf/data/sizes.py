"""Size tiers: a company's market-cap rank among one month's companies.

    from qf.data.sizes import TIERS, tiers
    t = tiers(m["mcap"], m["month"])     # rank (1 = biggest) and tier, within each month
    m[t["tier"] == "large"]

large = rank 1-500, mid = 501-1500, small = 1501-3000; past 3000 no tier.
This is how the Russell / S&P size indexes are cut (10/28): a tier holds the
same number of companies as prices rise, where a dollar floor widens (#500
was $12.5B in 2021-01, $16.7B in 2026-07). Rank among the companies you pass
- the eligible ones, so the tiers match the research (qf/research/ic.py).

The stored `size_group` column (qf/data/update.py SIZE_GROUPS) keeps P6's
dollar groups for every month; the trading pool stays $10B+ (min_mcap).
"""

from __future__ import annotations

import pandas as pd

TIERS = {"large": (1, 500), "mid": (501, 1500), "small": (1501, 3000)}


def tiers(mcap: pd.Series, month: pd.Series | None = None) -> pd.DataFrame:
    """Each row's rank by market cap (1 = biggest; within its month when
    `month` is given; ties in row order) and its tier, None past the last
    tier or without a market cap."""
    rank = (mcap.groupby(month) if month is not None else mcap).rank(ascending=False, method="first")
    tier = pd.Series(None, index=mcap.index, dtype=object)
    for name, (lo, hi) in TIERS.items():
        tier[rank.between(lo, hi)] = name
    return pd.DataFrame({"rank": rank, "tier": tier})


def edges(mcap: pd.Series) -> dict[str, float]:
    """One month's market cap at the last rank of each tier ({"large": 16.7e9,
    ...}); NaN for a tier the month does not fill."""
    m = mcap.dropna().sort_values(ascending=False).to_numpy()
    return {name: (m[hi - 1] if len(m) >= hi else float("nan")) for name, (_, hi) in TIERS.items()}
