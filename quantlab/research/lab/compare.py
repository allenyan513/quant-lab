"""Run the ruler on both sides, paired comparison, verdict (verdict rules confirmed by Allen 2026-11-20).

Paired comparison: the two models are measured on the same rating dates; for each rating date "main metric with the
addition - main metric of the baseline", then take the mean and the Newey-West t (lag = h).
Subtracting day by day cancels "whether that year's market was good", so the t of the difference is far more reliable
than the t of either side.

The new "useful" column = all of these hold:
1. Mean of the difference > 0 and Newey-West t >= 2;
2. The difference is > 0 in both 2008-2020 and 2021 onward;
3. The model with the addition does not break the guardrail on grade changes (long-term 25%, 100 / h % when h <= 3
  months).
"""
from dataclasses import dataclass

import pandas as pd

from .. import grading as G
from ..panel import SPLIT

_YES_NO = {"是": "yes", "否": "no"}            # values from summarise (notebooks use them too, keys and values unchanged) -> for display
_GUARD = {"正常": "ok", "破了": "broken"}
RULES = ("diff>0,t>=2", "diff>0 in both periods", "grade changes within guardrail")
SHORT = 3                         # horizons up to this many months get the looser guardrail


def guard(horizon: int) -> float:
    """Guardrail on grade changes (%): a grade must last as long as it promises, so at h <= 3 months at most 100 / h % may
    change grade on a rating date; longer horizons use the long-term guardrail (25%)."""
    return 100 / horizon if horizon <= SHORT else G.MAX_CHANGED


@dataclass
class Comparison:
    horizon: int
    base_ev: dict
    add_ev: dict
    base: dict                    # numbers from summarise
    add: dict
    diff: pd.Series               # per rating date: main metric with the addition - the baseline's
    diff_mean: float
    diff_t: float
    diff_old: float               # mean difference over 2008-2020
    diff_new: float               # 2021 onward
    rules: dict                   # each of RULES: whether it holds
    useful: bool

    def table(self) -> pd.DataFrame:
        """One table with three rows: baseline, with the addition, difference."""
        cols = ["main", "main_t", "08-20", "21+", "S-D", "changed", "coverage", "过线", "护栏"]
        t = pd.DataFrame({"Baseline": {k: self.base[k] for k in cols}, "Added": {k: self.add[k] for k in cols}}).T
        t.loc["Difference"] = {"main": self.diff_mean, "main_t": self.diff_t, "08-20": self.diff_old, "21+": self.diff_new,
                       "S-D": self.add["S-D"] - self.base["S-D"], "changed": self.add["changed"] - self.base["changed"],
                       "coverage": None, "过线": "useful" if self.useful else "not useful", "护栏": None}
        t["过线"] = t["过线"].replace(_YES_NO)
        t["护栏"] = t["护栏"].replace(_GUARD)
        return t[cols].rename(columns={"过线": "passed", "护栏": "guardrails"})

    def to_dict(self) -> dict:
        return {"horizon": self.horizon, "diff_mean": self.diff_mean, "diff_t": self.diff_t,
                "diff_2008_2020": self.diff_old, "diff_2021": self.diff_new, "rules": self.rules, "useful": self.useful,
                "base": {k: self.base[k] for k in ("main", "main_t", "08-20", "21+", "changed")},
                "add": {k: self.add[k] for k in ("main", "main_t", "08-20", "21+", "changed")}}


def compare(panel: pd.DataFrame, base_score: pd.Series, add_score: pd.Series, horizon: int) -> Comparison:
    """panel: the panel rows of the test period; the two scores share its index."""
    base_ev = G.evaluate(panel, base_score, horizon=horizon)
    add_ev = G.evaluate(panel, add_score, horizon=horizon)
    base, _ = G.summarise(base_ev)
    add, _ = G.summarise(add_ev)
    diff = (add_ev["main"] - base_ev["main"]).dropna()
    split = pd.Timestamp(SPLIT)
    old, new = diff[diff.index < split].mean(), diff[diff.index >= split].mean()
    mean, t = diff.mean(), G.newey_west_t(diff, horizon)
    rules = {RULES[0]: bool(mean > 0 and t >= 2),
             RULES[1]: bool(old > 0 and new > 0),
             RULES[2]: bool(add["changed"] <= guard(horizon))}
    return Comparison(horizon, base_ev, add_ev, base, add, diff, float(mean), float(t), float(old), float(new), rules,
                      all(rules.values()))

