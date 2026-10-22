"""
neutral.py  (P4 - copied from P3's sector_neutral.py)
=====================================================
The two helpers P3 built for sector neutralization, used by every P4 step.
"""

from __future__ import annotations

import warnings

import pandas as pd
from stock_data import SECTOR, YEAR

# A (year, sector) group with fewer values than this is left out of the
# within-sector ranking (P3: ranking a dozen companies is mostly noise).
MIN_SECTOR = 30


def by_year(values: pd.DataFrame, target: pd.Series, years: pd.Series) -> pd.DataFrame:
    """Spearman correlation of every column with `target`, one per year."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")   # a constant column has no correlation
        return pd.DataFrame({
            year: values.loc[idx].corrwith(target.loc[idx], method="spearman")
            for year, idx in years.groupby(years).groups.items()
        })


def sector_rank(values: pd.DataFrame | pd.Series, table: pd.DataFrame):
    """Percentile rank (0..1] WITHIN each (year, sector) - the neutralization.

    Groups that are too small, or where every value is the same, are left
    out (blank): their ranks would be noise, or fake a signal (P3).
    """
    keys = [table.loc[values.index, YEAR], table.loc[values.index, SECTOR]]
    groups = values.groupby(keys)
    ranks = groups.rank(method="average", pct=True)
    usable = (groups.transform("count") >= MIN_SECTOR) & (groups.transform("nunique") > 1)
    return ranks.where(usable)
