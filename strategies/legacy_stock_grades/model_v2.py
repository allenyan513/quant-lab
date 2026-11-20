"""Model v2: ROIC and earnings yield, each ranked as a percentile within the day's universe, then averaged (equal
weight), higher is better.

Source: 00_research/06_grades_models/4_multi_factor (epic allenyan513/qc-lab#11, #9). By the rule set in advance, none of
the three combinations was clearly better than ROIC (this one beats ROIC by only +0.04 percentage points a month, t 0.0).
Tied overall, Allen chose it by preference (2026-10-31): better since 2021 (main metric +3.7 vs +1.6), and less
dependent on large companies (size-neutral, since 2021 +3.3 vs +0.3). A judgment, not evidence.
The research's computation, copied word for word (the notebook's combo):
- ROIC = trailing 12-month operating income / invested capital (pre-tax); invested capital <= 0 or missing = no ROIC
  (as in model_v1).
- Earnings yield = trailing 12-month net income / market cap (factors.earnings_yield).
- A statement filed after the grading day: both treated as unknown.
- Percentiles are ranked over the whole universe (among companies that have the factor, ties averaged); score = the mean
  of the percentiles the company has.
- **Companies without ROIC are not graded** (missing_data), so the graded companies are exactly v1's, about 85%.

Interface as in model_v0 / model_v1: VERSION, LOOKBACK_DAYS, snapshot(f), score(snap, closes, today).
"""
import numpy as np
import pandas as pd

from model_v1 import _date, _num

VERSION = "v2"
LOOKBACK_DAYS = 100       # main.py: 60 sessions of close x volume for the $1M rule need ~90 calendar days


def snapshot(f):
    fs = f.financial_statements
    return {"operating_income": _num(fs.income_statement.operating_income.twelve_months),
            "invested_capital": _num(fs.balance_sheet.invested_capital.value),
            "net_income": _num(fs.income_statement.net_income.twelve_months),
            "market_cap": _num(f.market_cap),
            "file_date": _date(fs.file_date)}


def score(snap, closes, today=None):
    """today: the grading day (statements filed on or after it are unknown); default = the day after the last close."""
    if today is None:
        today = pd.Timestamp(closes.index[-1]) + pd.Timedelta(days=1) if len(closes) else pd.Timestamp.max
    late = pd.to_datetime(snap["file_date"], errors="coerce") >= pd.Timestamp(today)   # no date: known, as in research
    roic = (snap["operating_income"] / snap["invested_capital"].where(snap["invested_capital"] > 0)).where(~late)
    ey = (snap["net_income"] / snap["market_cap"].where(snap["market_cap"] > 0)).where(~late)
    pct = pd.DataFrame({"roic": roic, "earnings_yield": ey}).replace([np.inf, -np.inf], np.nan).rank(pct=True)
    scores = pct.mean(axis=1).where(roic.notna())
    return scores, {t: "missing_data" for t in scores.index[scores.isna()]}
