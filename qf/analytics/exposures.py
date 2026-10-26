"""What a portfolio is exposed to, decision by decision.

    sector_weights(result, data)       decisions x sectors: weight in each sector
    style_exposures(result, data)      decisions x styles: weighted z-score of each characteristic

A style exposure is the holdings' weighted average of the characteristic's
z-score across the whole eligible universe at that month end (winsorised at
the 1st / 99th percentile first, so a few absurd values cannot squash
everyone else towards zero): +0.5 on size = the holdings are half a standard deviation bigger than
the typical eligible company. Subtract a benchmark's to get the active
exposure. Everything is read through a Context at the decision, so it is
what the strategy could have known.
"""

from __future__ import annotations

import pandas as pd

from qf.data.context import Context, Data
from qf.sim.engine import Result

# Characteristic -> the monthly column it is measured by (P6's factors).
STYLES = {"size": "size", "value": "book_to_market", "momentum": "momentum_12_1",
          "quality": "return_on_capital", "volatility": "volatility_12m", "investment": "asset_growth"}


def _zscores(ctx: Context, cols: list[str]) -> pd.DataFrame:
    x = ctx.monthly(cols, ctx.universe()).astype(float)
    x = x.clip(x.quantile(0.01), x.quantile(0.99), axis=1)
    return (x - x.mean()) / x.std()


def sector_weights(result: Result, data: Data) -> pd.DataFrame:
    rows = {}
    for day, w in result.targets.items():
        sector = Context(data, day).sector(w.index).fillna("(none)")
        rows[day] = w.groupby(sector).sum()
    return pd.DataFrame(rows).T.fillna(0.0).sort_index()


def style_exposures(result: Result, data: Data, styles: dict[str, str] = STYLES) -> pd.DataFrame:
    """Styles whose column the store does not have are left out."""
    have = set(data.table("monthly").columns)
    styles = {k: v for k, v in styles.items() if v in have}
    rows = {}
    for day, w in result.targets.items():
        z = _zscores(Context(data, day), list(styles.values())).reindex(w.index)
        rows[day] = {name: _weighted(w, z[col]) for name, col in styles.items()}
    return pd.DataFrame(rows).T.sort_index()


def _weighted(w: pd.Series, z: pd.Series) -> float:
    ok = z.notna()
    return float((w[ok] * z[ok]).sum() / w[ok].sum()) if ok.any() and w[ok].sum() else float("nan")


def active(strategy: pd.DataFrame, benchmark: pd.DataFrame) -> pd.DataFrame:
    """Strategy minus benchmark on the strategy's decisions and columns."""
    cols = strategy.columns.union(benchmark.columns)
    return strategy.reindex(columns=cols).fillna(0.0) - benchmark.reindex(index=strategy.index,
                                                                         columns=cols).fillna(0.0)
