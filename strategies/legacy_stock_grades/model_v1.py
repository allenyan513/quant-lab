"""Model v1: ROIC = trailing 12-month operating income / invested capital (pre-tax), higher is better.

Source: 00_research/06_grades_models (epic allenyan513/qc-lab#11, #7). Of six single factors only this one cleared the
bar: grade S's share beating SPY a year later is 3.1 percentage points above the universe's (t 2.8, positive in both
2008-2020 and 2021+); among companies of similar market cap it still passes (+2.3, t 2.4, 2b_roic_vs_size), but with
market cap taken out it is only +0.3 since 2021. The research's computation is factors.roic, copied here word for word:
- Invested capital <= 0 or missing, or operating income missing: not graded (missing_data). Most banks and insurers have
  no invested capital, about 15% of the universe.
- A statement filed after the grading day: treated as unknown that day (missing_data).
No sector neutralization, no filling of missing values.

Interface as in model_v0 (main.py knows only these names): VERSION, LOOKBACK_DAYS, snapshot(f), score(snap, closes).
LOOKBACK_DAYS is only for main.py's dollar volume and data_through; ROIC itself does not look at prices.
"""
import numpy as np
import pandas as pd

VERSION = "v1"
LOOKBACK_DAYS = 100       # main.py: 60 sessions of close x volume for the $1M rule need ~90 calendar days


def _num(v):
    try:
        v = float(v)
        return v if np.isfinite(v) else np.nan
    except Exception:
        return np.nan


def _date(obj):
    try:
        obj = getattr(obj, "value", obj)
        d = pd.Timestamp(str(obj))
        return d if d.year > 1900 else pd.NaT
    except Exception:
        return pd.NaT


def snapshot(f):
    fs = f.financial_statements
    return {"operating_income": _num(fs.income_statement.operating_income.twelve_months),
            "invested_capital": _num(fs.balance_sheet.invested_capital.value),
            "file_date": _date(fs.file_date)}


def score(snap, closes, today=None):
    """today: the grading day (statements filed on or after it are unknown); default = the day after the last close."""
    if today is None:
        today = pd.Timestamp(closes.index[-1]) + pd.Timedelta(days=1) if len(closes) else pd.Timestamp.max
    ic = snap["invested_capital"].where(snap["invested_capital"] > 0)
    roic = snap["operating_income"] / ic
    late = pd.to_datetime(snap["file_date"], errors="coerce") >= pd.Timestamp(today)   # no date: known, as in research
    scores = roic.where(~late)
    return scores, {t: "missing_data" for t in scores.index[scores.isna()]}
