"""Model v4: the definition of the old online main model v2, with the data switched to FMP (decision D1). On the new platform it is the shadow model (Allen 2026-11-19:
on FMP data v4 does not pass the qualification line and v5 does, so the main model is now v5).

The old definition is in legends/qc-lab/quantconnect/04_stock_grades/model_v2.py:
- ROIC and earnings yield are each ranked into a percentile within that day's pool (ranked only among companies that have the feature; ties take the average).
- Score = the average of the percentiles the company has.
- **Companies without ROIC are not rated** (missing_data).
The old code's rule "report published after the rating day = both features counted as unknown" is no longer needed, since the new data is point-in-time correct (see
the note in quantlab/features/registry.py).
"""
import pandas as pd

VERSION = "v4"
PRODUCT = "grades"
SCHEMA = 2
UNIVERSE = "us_top3000_adv1m"
FEATURES = ["roic", "earnings_yield"]
DESCRIPTION = "ROIC and earnings yield, each ranked as a percentile within the day's universe, equally weighted; no ROIC = not graded. The v2 definition on FMP data"


def score(x: pd.DataFrame) -> tuple[pd.Series, dict[int, str]]:
    """x: the features table of one rating day, row index sid, only in_universe rows. Returns (score, reason). Pure function."""
    f = x[FEATURES].astype("float64")
    pct = f.rank(pct=True)                                  # ranked only among companies that have the feature; ties take the average
    scores = pct.mean(axis=1).where(f["roic"].notna())      # average of whichever are present, but ROIC is required
    scores = scores.rename("score")
    return scores, {sid: "missing_data" for sid in scores.index[scores.isna()]}
