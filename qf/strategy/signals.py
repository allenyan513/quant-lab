"""Scoring helpers."""

from __future__ import annotations

import pandas as pd


def group_rank(values: pd.Series, groups: pd.Series | None = None, min_group: int = 30) -> pd.Series:
    """Percentile rank (0..1, ties averaged) within each group.

    A group with fewer than `min_group` values, or where every value is the
    same, gets no rank: its tied rank 0.5 + 1/(2n) would depend on the
    group's size and fake a signal (the P3 lesson; P6 validate.sector_rank).
    """
    v = values.astype(float)
    if groups is None:
        groups = pd.Series("all", index=v.index)
    g = v.groupby(groups.reindex(v.index))
    usable = (g.transform("count") >= min_group) & (g.transform("nunique") > 1)
    return g.rank(pct=True).where(usable)


def sector_rank(values: pd.Series, sectors: pd.Series, min_group: int = 30) -> pd.Series:
    return group_rank(values, sectors, min_group)


def centered(rank: pd.Series, missing: float = 0.0) -> pd.Series:
    """rank - 0.5, from -0.5 (worst) to +0.5 (best); missing = the middle (P4)."""
    return (rank - 0.5).fillna(missing)
