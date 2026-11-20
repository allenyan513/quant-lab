"""Placeholder model v0: only to make the 04_stock_grades pipeline run, not a stock-picking method.

Two factors, half each: 12-1 month momentum (the gain over the last 12 months leaving out the latest month) and earnings
yield (E/P, Morningstar valuation_ratios.earning_yield). Each is taken as a percentile over the whole universe; their
mean is the score. No sector neutralization, no filling of missing values: missing either one = not graded (missing_data).

Every model file has the same interface; main.py knows only these names:
    VERSION        written into the push as model_version
    LOOKBACK_DAYS  how many calendar days of adjusted closes main.py fetches
    snapshot(f)    takes the fields the model needs from one stock's Fundamental, returns a dict
    score(snap, closes, today) -> (scores, reasons)
        snap: DataFrame, rows are tickers, columns are snapshot's fields
        closes: DataFrame, rows are trading days, columns are tickers, adjusted closes
        scores: Series ticker -> score, higher is better, NaN = not graded
        reasons: dict ticker -> "missing_data", one reason for each NaN
"""
import numpy as np
import pandas as pd

VERSION = "v0"
LOOKBACK_DAYS = 400       # 12-1 momentum needs 253 trading days of closes
SKIP, YEAR = 21, 252      # trading days


def snapshot(f):
    ey = f.valuation_ratios.earning_yield
    return {"earnings_yield": float(ey) if ey == ey else np.nan}


def score(snap, closes, today=None):     # today: unused, same call as model_v1
    if len(closes) > YEAR:
        momentum = closes.iloc[-1 - SKIP] / closes.iloc[-1 - YEAR] - 1
    else:
        momentum = pd.Series(np.nan, index=closes.columns)
    df = pd.DataFrame({"momentum": momentum.reindex(snap.index),
                       "earnings_yield": snap["earnings_yield"]})
    ok = df.notna().all(axis=1)
    scores = df[ok].rank(pct=True).mean(axis=1).reindex(df.index)
    return scores, {t: "missing_data" for t in df.index[~ok]}
