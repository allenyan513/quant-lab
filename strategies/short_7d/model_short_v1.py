"""The first model of the short-term trading signal (issue #145): where the return over the next 7 trading days ranks within the pool.

A trained model (LightGBM, average of 5 models), with the trees at <data dir>/models/short_v1/model.json.gz
(format and rules in quantlab/models/trained.py). Research and results are in notebooks 5, 6, 7 of research/02_grades_short.

Differences from the research prototype (26 features): no ey_own_pct (the earnings yield's position within its own past 3 years; not yet in the official features table);
ret_21d and mom_12_1 are replaced by the existing reversal_1m (opposite sign, no effect on trees) and momentum_12_1.

Every stock is scored (the trees handle missing features themselves), so there is no "not rated" reason.
**score reads the model file** (read once, sha256 checked): this is the exception to "score is a pure function"; the file is never changed once written, so the same input always gives the same score.
"""
from datetime import date

import pandas as pd
from quantlab.models import trained

VERSION = "short_v1"
PRODUCT = "grades_short"
SCHEMA = 2
UNIVERSE = "us_top3000_adv1m"
HORIZON_DAYS = 7
FEATURES = ["ret_1d", "ret_3d", "ret_5d", "ret_10d", "reversal_1m", "ret_63d", "momentum_12_1", "rsi_14", "rsi_5",
            "ma_20", "ma_50", "ma_200", "high_52w", "range_20d", "vol_20d", "vol_60d", "volume_1d", "volume_5d",
            "down_volume_10d", "roic", "profit_stability", "gross_profitability", "sue", "earnings_yield", "log_cap"]
DESCRIPTION = "LightGBM (average of 5 models) on 25 price, volume and fundamental features, trained on the rank of the next 7 trading days' return within the universe"
MODEL_SHA256 = "d88946f8f881a2750bb954957bc07e03119a85b918aa685e5b8a5ab2586ae411"   # trained on 2026-11-22, data through 2026-11-10
TRAINED_THROUGH = date(2026, 11, 10)      # training has seen rating days up to and including this day: scoring a backtest on these days does not count


def score(x: pd.DataFrame) -> tuple[pd.Series, dict[int, str]]:
    """x: the features table of one rating day, row index sid, only in_universe rows. Returns (score, reason); the higher the score, the more likely to rank near the front over the next 7 days."""
    return trained.score(x, VERSION, FEATURES, MODEL_SHA256)
