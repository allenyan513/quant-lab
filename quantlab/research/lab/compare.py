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
from .. import short as SH
from ..panel import SPLIT

_YES_NO = {"是": "yes", "否": "no"}            # values from summarise (notebooks use them too, keys and values unchanged) -> for display
_GUARD = {"正常": "ok", "破了": "broken"}
RULES = ("diff>0,t>=2", "diff>0 in both periods", "grade changes within guardrail")


def guard(horizon: int) -> float:
    """Guardrail on grade changes (%)."""
    return SH.max_changed(horizon) if horizon <= SH.MAX_SHORT else G.MAX_CHANGED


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
    short: pd.DataFrame | None    # when h <= 3, how each side does on the short-term rules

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


def compare(panel: pd.DataFrame, base_score: pd.Series, add_score: pd.Series, horizon: int,
            short_rules: bool = True) -> Comparison:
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
    short = None
    if short_rules and horizon <= SH.MAX_SHORT and "beat_1m" in panel and {"roic", "earnings_yield"} <= set(panel):
        short = short_table(panel, {"Baseline": base_score, "Added": add_score}, {"Baseline": base_ev, "Added": add_ev},
                            horizon)
    return Comparison(horizon, base_ev, add_ev, base, add, diff, float(mean), float(t), float(old), float(new), rules,
                      all(rules.values()), short)


def short_table(panel: pd.DataFrame, scores: dict, evs: dict, horizon: int) -> pd.DataFrame:
    """The four rules for short-term grades (quantlab/research/short.py), one row per score."""
    close = SH.closeness_to_v4(panel, pd.DataFrame(scores))
    rows = {}
    for name, s in scores.items():
        r, c = G.summarise(evs[name])
        other = [h for h in SH.HORIZONS if h != horizon]
        others = {h: G.summarise(G.evaluate(panel, s, horizon=h))[0]["main"] for h in other if f"beat_{h}m" in panel}
        rows[name] = {"main": r["main"], "t": r["main_t"],
                      **{f"main {h}m": v for h, v in others.items()},
                      "rank corr with v4": close.loc[name, "rank_corr"], "S also in v4 S (%)": close.loc[name, "S_in_v4_S"],
                      "grade changes (%)": r["changed"],
                      "1 passes": c[G.CHECKS[0]] and c[G.CHECKS[1]],
                      "2 other h>0": any(v > 0 for v in others.values()),
                      "3 unlike v4": bool(close.loc[name, "rank_corr"] <= SH.MAX_RANK_CORR
                                         and close.loc[name, "S_in_v4_S"] <= SH.MAX_S_IN_V4_S),
                      "4 grade changes": r["changed"] <= SH.max_changed(horizon)}
    t = pd.DataFrame(rows).T
    t["candidate"] = t[["1 passes", "2 other h>0", "3 unlike v4", "4 grade changes"]].all(axis=1)
    return t
