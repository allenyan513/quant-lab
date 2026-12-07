"""Rolling training. Extracted from the notebooks research/01_grades_long/5-7, with seed averaging added.

- Features: a stock's own columns are ranked within each rating date (0-1, missing stays empty); market series (the same
  for everyone on a day) go in as raw values.
- Train once per test year Y: only rating dates "whose answers were revealed before year Y began", i.e. rating date <
  Jan 1 of year Y - h months.
- For each test year, one model per preset seed is trained and the scores are averaged.

Needs lightgbm (a dev dependency), so it is imported only when used.
"""
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .presets import Preset


@dataclass
class Fit:
    score: pd.Series              # score of each row in the test period (seed average), index matches the panel
    importance: pd.DataFrame      # rows: test year; columns: features; values: importance (gain) as % of that year's total, seed average
    curve: pd.DataFrame           # learning curve: year, trees, seen (days used in training), unseen (the year not seen), main metric in percentage points
    models: list                  # models of the last test year (one per seed), for partial dependence plots
    last_train: pd.DataFrame      # training features of the last test year (sampled for partial dependence plots)


def design(panel: pd.DataFrame, stock: Sequence[str], market: Sequence[str] = ()) -> pd.DataFrame:
    """Model input: the stock columns ranked within each rating date, market series as raw values. Column order = stock
    + market."""
    x = panel.groupby("date")[list(stock)].rank(pct=True) if stock else pd.DataFrame(index=panel.index)
    for name in market:
        x[name] = panel[name].astype("float64")
    return x[list(stock) + list(market)]


def answer(panel: pd.DataFrame, preset: Preset, horizon: int) -> pd.Series:
    if preset.objective == "binary":
        return panel[f"beat_{horizon}m"]
    if preset.objective == "regression":
        return panel.groupby("date")[f"excess_{horizon}m"].rank(pct=True)
    raise ValueError(f"Unsupported training objective {preset.objective!r}")


def split(dates: pd.Series, year: int, horizon: int) -> tuple[pd.Series, pd.Series]:
    """(train rows, test rows): score year `year`, training only uses rows with rating date < Jan 1 of year - horizon
    months."""
    cutoff = pd.Timestamp(year, 1, 1) - pd.DateOffset(months=horizon)
    return dates < cutoff, dates.dt.year == year


def scoring_years(panel: pd.DataFrame, preset: Preset) -> list[int]:
    return list(range(preset.first_test_year, int(panel["date"].dt.year.max()) + 1))


def top_minus_base(score, beat, dates) -> float:
    """Per rating date: share of the top 10% by score that beat - the share of all that day; averaged over rating dates
    (percentage points). Same meaning as the main metric, used for the learning curve."""
    t = pd.DataFrame({"s": np.asarray(score), "b": np.asarray(beat), "date": np.asarray(dates)}).dropna()
    if t.empty:
        return np.nan
    t["top"] = t.groupby("date")["s"].rank(pct=True, ascending=False) <= 0.1
    return float((t[t["top"]].groupby("date")["b"].mean() - t.groupby("date")["b"].mean()).mean() * 100)


def walk_forward(panel: pd.DataFrame, x: pd.DataFrame, preset: Preset, horizon: int, *, curve: bool = True) -> Fit:
    """panel: the panel sorted by (date, sid), with beat_hm / excess_hm. x: the result of design(), same index as
    panel."""
    import lightgbm as lgb  # lazy: dev dependency (lightgbm), not installed in production

    y = answer(panel, preset, horizon)
    beat = panel[f"beat_{horizon}m"]
    dates = panel["date"]
    has_answer = y.notna()
    score = pd.Series(np.nan, index=panel.index)
    importance, points, models, last_train = {}, [], [], None
    for year in scoring_years(panel, preset):
        train, test = split(dates, year, horizon)
        train &= has_answer
        if not test.any() or train.sum() < 1000:
            continue
        preds, gains, models = [], [], []
        seen = {k: [] for k in preset.checkpoints} if curve else {}
        unseen = {k: [] for k in preset.checkpoints} if curve else {}
        for seed in preset.seeds:
            b = lgb.train(preset.params(seed), lgb.Dataset(x[train], y[train]), preset.rounds)
            preds.append(b.predict(x[test]))
            gains.append(b.feature_importance("gain"))
            models.append(b)
            for k in seen:
                seen[k].append(b.predict(x[train], num_iteration=k))
                unseen[k].append(b.predict(x[test], num_iteration=k))
        score[test] = np.mean(preds, axis=0)
        g = np.mean(gains, axis=0)
        importance[year] = pd.Series(g / g.sum() * 100 if g.sum() > 0 else g, index=x.columns)
        for k in seen:
            points.append({"year": year, "trees": k,
                           "seen": top_minus_base(np.mean(seen[k], axis=0), beat[train], dates[train]),
                           "unseen": top_minus_base(np.mean(unseen[k], axis=0), beat[test], dates[test])})
        last_train = x[train]
    return Fit(score=score, importance=pd.DataFrame(importance).T, curve=pd.DataFrame(points), models=models,
               last_train=last_train if last_train is not None else x.iloc[:0])


def partial_dependence(models, sample: pd.DataFrame, column: str, grid=None) -> pd.Series:
    """Partial dependence: set `column` of every row in sample to each value on grid and see how the mean score (seed
    average) changes. Relative to the mean."""
    if grid is None:
        lo, hi = sample[column].quantile([0.02, 0.98])
        grid = np.linspace(lo, hi, 25)
    out = []
    for v in grid:
        s = sample.copy()
        s[column] = v
        out.append(np.mean([m.predict(s) for m in models]))
    out = pd.Series(out, index=grid)
    return out - out.mean()
