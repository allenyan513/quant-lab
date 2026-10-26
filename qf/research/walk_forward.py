"""Walk-forward: train a model only on what was known, score the next month.

P9's lesson: a random split leaks (same-month neighbours), and even a
time split leaks if a training example's LABEL is not yet known. qf's time
model gives the purge for free: an example from month m with an h-month
label is known at the end of month m + h, so at decision month M it may be
used only if

    m + h + embargo <= M

(embargo = extra months of distance, P9's 'embargo').

    from qf.research.ic import build_panel
    from qf.research.walk_forward import walk_forward

    panel = build_panel(features, "2019-01-01", "2026-08-31", data)   # features(ctx, sids) -> DataFrame
    panel["score"] = walk_forward(panel, cols, fit, predict, start="2023-01")
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd

from qf.research.ic import rank_within


def usable(months: pd.Series, decision: pd.Period, horizon: int = 1, embargo: int = 0) -> pd.Series:
    """Rows whose h-month label is known at the end of `decision` month."""
    return (months + (horizon + embargo)) <= decision


def walk_forward(panel: pd.DataFrame, features: list[str], fit: Callable, predict: Callable | None = None,
                 start=None, horizon: int = 1, embargo: int = 0, min_train_months: int = 24,
                 every: int = 1, target: str = "rank", min_group: int = 30) -> pd.Series:
    """Out-of-sample scores, one month at a time.

    fit(X, y) -> model; predict(model, X) -> array (default: model.predict).
    target="rank": the label is the forward return ranked within (month,
    sector) minus 0.5 (P9 - one +900% month cannot dominate); "raw": as is.
    Refit every `every` months; months before `start` or with fewer than
    `min_train_months` usable months get no score.
    """
    predict = predict or (lambda model, X: model.predict(X))
    y_col = f"fwd_{horizon}"
    y = rank_within(panel, y_col, min_group) - 0.5 if target == "rank" else panel[y_col]
    months = panel["month"]
    tests = sorted(m for m in months.unique() if start is None or m >= pd.Period(start, "M"))
    out = pd.Series(np.nan, index=panel.index)
    model = None
    for i, M in enumerate(tests):
        if model is None or i % every == 0:
            ok = usable(months, M, horizon, embargo) & y.notna()
            if months[ok].nunique() < min_train_months:
                model = None
                continue
            model = fit(panel.loc[ok, features], y[ok])
        now = months == M
        out[now] = predict(model, panel.loc[now, features])
    return out
