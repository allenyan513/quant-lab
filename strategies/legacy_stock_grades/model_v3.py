"""Model v3: v2, with its top 30% (S + A) re-ranked by profit stability; B / C / D are exactly v2's.

Source: 00_research/06_grades_models/7_rerank_top30 (epic allenyan513/qc-lab#11, #41, deployed by #42). v2's S is no
better than its A because its score curve is a step (#39). Re-ranking v2's top 30% by profit stability was the only
re-ranking that passed the rule set in advance: S minus A +2.89 percentage points (t 2.09, both periods > 0), main metric
+5.0 (t 4.0). It is a style bet: S turns steady, large, defensive, so S loses to A in years when volatile stocks lead a
rally (2009, 2020, 2025) and wins in flat or falling years.
The research's computation, word for word:
- v2's score (model_v2.score) over the day's universe, graded 10/20/40/20/10 (grades.assign, schema 2): S + A = the
  top 30%.
- Inside those, the percentile of profit_stability (minus the coefficient of variation of quarterly net income over
  the last 8 quarters, at least 6; the data store's features table, datasets/features.py) among the ones that have it;
  unknown = the middle (0.5).
- Score = 1 + that percentile for the top 30% (above every v2 score, which is at most 1), v2's score for the rest: the
  same companies stay in S + A, the top third of them by profit stability become S.
profit_stability changes only monthly: main.py joins features' row of the grading month by sid (FEATURES below), or
the month before while the month's row is not in the store yet (the monthly update runs from the month's second trading
day; Allen, 2026-11-03).

Interface as in model_v0 .. v2: VERSION, LOOKBACK_DAYS, snapshot(f), score(snap, closes, today); plus FEATURES, the
features columns main.py joins into snap before score.
"""
import grades
import model_v2

VERSION = "v3"
LOOKBACK_DAYS = model_v2.LOOKBACK_DAYS
FEATURES = ["profit_stability"]
SCHEMA = 2                 # the top 30% is S + A of schema 2's 10/20/40/20/10


def snapshot(f):
    return {**model_v2.snapshot(f), "sid": str(f.symbol.id)}


def score(snap, closes, today=None):
    """snap needs model_v2's columns and profit_stability (main.py joins it from features)."""
    v2, reasons = model_v2.score(snap, closes, today)
    g = grades.assign(v2, schema=SCHEMA)
    top = g.index[g["grade"].isin(["S", "A"])]
    p = snap.loc[top, "profit_stability"].astype(float).rank(pct=True).fillna(0.5)
    v3 = v2.copy()
    v3.loc[top] = 1 + p
    return v3, reasons
