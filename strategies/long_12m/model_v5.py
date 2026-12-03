"""Model v5: the definition of the old online shadow model v3, with the data switched to FMP (decision D1). On the new platform it is the main model (Allen 2026-11-19:
on FMP data v5 passes the qualification line and v4 does not).

The old definition is in legends/qc-lab/quantconnect/04_stock_grades/model_v3.py:
- First compute v4's score and assign grades by schema 2: S + A = the top 30%.
- Within that 30%, rank by profit stability (profit_stability) as a percentile; those without this feature go in the middle (0.5).
- The top 30%'s score = 1 + this percentile (v4's score is at most 1, so they still rank above the rest as a group); B, C, D are identical to v4, one by one.

"Top 30%" uses the same ranking as research.grading.assign_grades: scores from high to low, ties broken by symbol alphabetical order; the count
matches its cut at 0.3 (CUTS). So this 30% is exactly the S plus A grades.
"""
import pandas as pd
from quantlab import models

VERSION = "v5"
PRODUCT = "grades"
SCHEMA = 2
UNIVERSE = "us_top3000_adv1m"
FEATURES = ["roic", "earnings_yield", "profit_stability"]
DESCRIPTION = "The top 30% of v4 (S and A) re-ranked by profit stability; B, C and D are exactly v4. The v3 definition on FMP data"
TOP_TENTHS = 3                     # top 30%: schema 2's S (10%) plus A (20%)


def score(x: pd.DataFrame) -> tuple[pd.Series, dict[int, str]]:
    """x: the features table of one rating day, row index sid, only in_universe rows. Returns (score, reason). Pure function.
    When x has a symbol column, ties are broken by symbol (consistent with research.grading.assign_grades); otherwise by sid."""
    base, reasons = models.get("v4").score(x)          # v4 is in this folder: model_v4.py
    graded = base.dropna()
    key = x["symbol"].astype(str) if "symbol" in x.columns else pd.Series(x.index.astype(str), index=x.index)
    order = sorted(graded.index, key=lambda s: (-graded[s], key[s]))
    top = order[:_top_count(len(order))]
    stab = x.loc[top, "profit_stability"].astype("float64").rank(pct=True).fillna(0.5)   # unknown ones go in the middle
    out = base.copy()
    out.loc[top] = 1 + stab
    return out, reasons


def _top_count(n: int) -> int:
    """How many of n rated stocks are S or A: the count of i (from 0) with 10*i < 3*n (the same count as the 0.3 cut of research.grading.CUTS)."""
    return sum(10 * i < TOP_TENTHS * n for i in range(n))
