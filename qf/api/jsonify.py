"""pandas -> the api's JSON (docs/web-design.md section 5): series as columns,
NaN as null, dates YYYY-MM-DD, months YYYY-MM."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd


def value(v):
    """One cell as plain JSON."""
    if v is None or v is pd.NaT:
        return None
    if isinstance(v, pd.Period):
        return str(v)
    if isinstance(v, (pd.Timestamp, np.datetime64)):
        return None if pd.isna(v) else f"{pd.Timestamp(v):%Y-%m-%d}"
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return None if math.isnan(v) or math.isinf(v) else float(v)
    return v


def columns(df: pd.DataFrame, index: str | None = None) -> dict:
    """{index: [...], col: [...], ...}; the index is left out when `index` is None."""
    out = {index: [value(v) for v in df.index]} if index else {}
    for c in df.columns:
        out[str(c)] = [value(v) for v in df[c].to_numpy(dtype=object)]
    return out


def rows(df: pd.DataFrame, index: str | None = None) -> list[dict]:
    """[{col: v, ...}, ...]; with `index`, the index goes in first under that name."""
    d = df.reset_index(names=index) if index else df
    cols = [str(c) for c in d.columns]
    return [{c: value(v) for c, v in zip(cols, r)} for r in d.itertuples(index=False, name=None)]


def record(d: dict) -> dict:
    return {str(k): (record(v) if isinstance(v, dict) else value(v)) for k, v in d.items()}
