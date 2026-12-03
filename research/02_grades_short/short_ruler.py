"""Extra rules for the old 3-month short-term grades (replaced by the 7-day signal on 2026-11-20; kept for notebooks 1-3 and
01_grades_long/6-7, next to them since 2026-12-03). Moved from
legends/qc-lab/quantconnect/00_research/02_grades_short/short_ruler.py, logic unchanged.

Short-term grade: S = the 10% most likely to beat SPY over the next h months. The stock pool, answers, grading, main
metric and pass rule are all the same as the long-term grade
(grading.py, evaluate(..., horizon=h)). What is specific to the short term is the rule for "choosing h", fixed before
any result came out (2026-11-13).
A factor (or model) is a candidate at h only if it meets all of these:
1. Passes at h: main metric > 0, Newey-West t >= 2 (lag = h), both segments > 0;
2. The curve makes sense: the main metric is also > 0 at another h (not a lone spike);
3. Not the long-term grade under another name: rank correlation with the long-term main model score (averaged over
  rating dates) <= 0.5, and at most 1/3 of its S is also in the long-term main model's S (v4, the main model when these
  rules were fixed on 2026-11-13; v5 has been the main model since 2026-11-19);
4. A grade must last as long as it promises: share changing grade on each rating date <= 100 / h % (no effect at 1
  month);
5. With several candidates: the longest h wins, then compare t.
No candidate: no short-term grade is issued.

h is measured only at 1 month and 3 months (Allen, 2026-11-13).
Differences from the old code: the long-term main model then was v4 instead of v2 (same definition, data changed to FMP);
month became date, ticker became symbol.
"""
import pandas as pd

from quantlab.research.grading import assign_grades

HORIZONS = (1, 3)
MAX_SHORT = 3
MAX_RANK_CORR = 0.5               # rule 3
MAX_S_IN_V4_S = 100 / 3           # rule 3: share of its S that is also in the S of v4 (%)


def max_changed(h: int) -> float:
    """Rule 4: at h months, the most companies (%) that may change grade on each rating date."""
    return 100 / h


def v4_score(u: pd.DataFrame) -> pd.Series:
    """The v4 score on the panel (definition in strategies/long_12m/model_v4.py, computed per rating date): the average of
    the day's
    percentiles of ROIC and earnings yield; those without ROIC are not rated."""
    pct = u[["roic", "earnings_yield"]].groupby(u["date"]).rank(pct=True)
    return pct.mean(axis=1).where(u["roic"].notna())


def closeness_to_v4(u: pd.DataFrame, f: pd.DataFrame) -> pd.DataFrame:
    """Numbers rule 3 needs, one row per column of f (scores aligned to the rows of u), averaged over rating dates:
    rank_corr = Spearman correlation with the v4 score; S_in_v4_S = share of its S that is also in the S of v4 (%, 10
    under random grading);
    S_in_v4_SA = share also in S or A of v4 (30 under random). This is a property of the score itself, independent of
    h."""
    v4 = v4_score(u)
    g_v4 = assign_grades(u, v4)
    out = {}
    for name in f.columns:
        g = assign_grades(u, f[name])
        x = pd.DataFrame({"date": u["date"], "a": f[name], "b": v4, "g": g, "g2": g_v4})
        both = x.dropna(subset=["a", "b"])
        r = both[["a", "b"]].groupby(both["date"]).rank()                    # Spearman = Pearson on ranks
        rc = r.groupby(both["date"]).apply(lambda t: t["a"].corr(t["b"]))
        s = x[x["g"] == 0]
        out[name] = {"rank_corr": rc.mean(),
                     "S_in_v4_S": (s["g2"] == 0).groupby(s["date"]).mean().mean() * 100,
                     "S_in_v4_SA": (s["g2"] <= 1).groupby(s["date"]).mean().mean() * 100}
    return pd.DataFrame(out).T.loc[list(f.columns)]


def candidates(res: pd.DataFrame, overlap: pd.DataFrame, horizons=HORIZONS) -> pd.DataFrame:
    """Rules 1-4, one row per factor x per h <= 3. res: one row per factor and h, with the summarise columns plus
    factor, horizon,
    passed (boolean); overlap: the result of closeness_to_v4. Returns a table sorted by factor."""
    horizons = tuple(horizons)
    main_grid = res.pivot(index="factor", columns="horizon", values="main")
    rows = []
    for _, r in res[res["horizon"] <= MAX_SHORT].iterrows():
        name, h = r["factor"], r["horizon"]
        i = horizons.index(h)
        neighbours = [horizons[j] for j in (i - 1, i + 1) if 0 <= j < len(horizons)]
        rules = {"1_passes": bool(r["passed"]),
                 "2_other_h>0": any(main_grid.loc[name, n] > 0 for n in neighbours),
                 "3_unlike_v4": bool(overlap.loc[name, "rank_corr"] <= MAX_RANK_CORR
                                 and overlap.loc[name, "S_in_v4_S"] <= MAX_S_IN_V4_S),
                 "4_changes<=100/h": bool(r["changed"] <= max_changed(h))}
        rows.append({"factor": name, "horizon": h, "main": r["main"], "t": r["main_t"], "changed": r["changed"],
                     **rules, "candidate": all(rules.values())})
    return pd.DataFrame(rows).sort_values(["factor", "horizon"])


def choose(cand: pd.DataFrame) -> pd.DataFrame:
    """Rule 5: rank the candidates (longer h first, then t); empty table = no short-term grade."""
    return cand[cand["candidate"]].sort_values(["horizon", "t"], ascending=[False, False])
