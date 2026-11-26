"""The ruler. Moved from legends/qc-lab/quantconnect/00_research/grading.py, logic unchanged.

Rules (fixed with Allen on 2026-10-31, before any result came out):
- Grading: sort by (-score, code), S 10% / A 20% / B 40% / C 20% / D 10%.
- Answer: whether the total return over h months from the rating date close beat SPY (panel.py).
- Baseline: random grading. Every grade's share beating SPY equals the share of the whole stock pool.
- Main metric: per rating date, "share of grade S beating SPY - share of the whole pool" (percentage points); under
  random grading the main metric is 0.
- Pass: main metric > 0 and Newey-West t >= 2 (lag = h months), and both 2008-2020 and 2021 onward are > 0.
- Guardrails (not scored, only checked for breaks): the average excess return of grade S must not be clearly below the
  pool (t > -2);
    fewer than 25% of companies change grade on each rating date.
- Shown only, not checked: median 60-day turnover of grade S / the pool's (capacity: a model should not win by the
  hardest-to-trade stocks).

Only three differences from the old code:
1. The old month (integer month) became date (rating date), ticker became symbol; "last month's grade" became "the
  previous rating date's grade".
2. evaluate is split in two layers: evaluate (takes scores) and evaluate_grades (takes grades, used for backtest
  results), sharing one calculation.
      The result gains n (number of rated names per rating date).
3. Added to_evaluation: turns the result into evaluation.json.
Also, the keys and values summarise uses for the pass check and the verdict are Chinese names (the numbers are
identical; kept as is because notebooks read them).
"""
import numpy as np
import pandas as pd

from .panel import SPLIT, answer_cols

GRADES = list("SABCD")
CUTS = (0.1, 0.3, 0.7, 0.9)          # S 10 / A 20 / B 40 / C 20 / D 10
NW_LAGS = 12
MAX_CHANGED = 25.0                   # guardrail: companies changing grade on each rating date (%)
RANDOM_DRAWS = 1000                  # with 200 draws, changing 5 of 463,960 rows moves the luck share between 2.5% and 5.0% (2026-10-31)
MIN_T_MONTHS = 12                    # fewer than 12 rating dates: no t

CHECKS = ("main>0,t>=2", "两段都>0", "ex_s_t>-2", "changed<25")      # keys of checks in evaluation.json


def _split() -> pd.Timestamp:
    return pd.Timestamp(SPLIT)


def _with_answer(d: pd.DataFrame, score, horizon: int):
    """Rows of d that have an answer for this horizon, and the scores aligned to those rows (a Series aligns by row
    index, an array by position)."""
    keep = d[answer_cols(horizon)[0]].notna()
    score = pd.Series(score, index=d.index) if not isinstance(score, pd.Series) else score.reindex(d.index)
    return d[keep], score[keep]


def newey_west_t(x, lags: int = NW_LAGS) -> float:
    """Newey-West t of the mean (Bartlett weights). Empty for fewer than 12 values."""
    x = pd.Series(x).dropna().to_numpy(dtype=float)
    T = len(x)
    if T < MIN_T_MONTHS:
        return np.nan
    dm = x - x.mean()
    var = dm @ dm / T
    for lag in range(1, lags + 1):
        var += 2 * (1 - lag / (lags + 1)) * (dm[lag:] @ dm[:-lag] / T)
    return x.mean() / np.sqrt(var / T) if var > 0 else np.nan


def assign_grades(d: pd.DataFrame, score, cuts=CUTS) -> pd.Series:
    """0 = S ... 4 = D; empty = not rated. On each rating date sort by (-score, code); the grade of the i-th name (from
    0) out of n is
    the number of cuts satisfying i / n >= cut."""
    s = pd.DataFrame({"date": d["date"], "symbol": d["symbol"], "score": score}).dropna(subset=["score"])
    s = s.sort_values(["date", "score", "symbol"], ascending=[True, False, True])
    frac = (s.groupby("date").cumcount() / s.groupby("date")["score"].transform("size")).to_numpy()
    grade = (frac[:, None] >= np.asarray(cuts)[None, :] - 1e-12).sum(axis=1).astype(float)
    return pd.Series(grade, index=s.index).reindex(d.index)


def evaluate(d: pd.DataFrame, score, cuts=CUTS, horizon: int = 12) -> dict:
    """Given scores: keep only rows with an answer for this horizon, grade, then evaluate. For research."""
    d, score = _with_answer(d, score, horizon)
    return evaluate_grades(d, assign_grades(d, score, cuts), horizon)


def evaluate_grades(d: pd.DataFrame, grade, horizon: int = 12) -> dict:
    """Given grades (0 = S ... 4 = D, empty = not rated): evaluate. Backtest results use this. Rows without an answer
    for this horizon do not count.
    Returns a series per rating date: base, hit (share beating by grade), main, s_d, ex_s_all, changed, adv_s_all, n,
    plus coverage (%) and horizon."""
    d, grade = _with_answer(d, grade, horizon)
    beat_col, ex_col = answer_cols(horizon)
    x = pd.DataFrame({"date": d["date"], "sid": d["sid"], "grade": grade,
                      "beat": d[beat_col] * 100, "ex": d[ex_col] * 100})
    graded = x[x["grade"].notna()]
    base = x.groupby("date")["beat"].mean()
    hit = graded.groupby(["date", "grade"])["beat"].mean().unstack().reindex(index=base.index, columns=range(5))
    hit.columns = GRADES
    mean_ex = graded.groupby(["date", "grade"])["ex"].mean().unstack().reindex(index=base.index, columns=range(5))
    mean_ex.columns = GRADES
    s_idx = graded.index[graded["grade"] == 0]
    adv = (d.loc[s_idx].groupby("date")["adv_60d"].median() / d.groupby("date")["adv_60d"].median()
           if "adv_60d" in d else pd.Series(dtype=float))
    order = sorted(base.index)
    nxt = dict(zip(order[:-1], order[1:], strict=True))                 # previous rating date -> this one
    prev = graded[["sid", "date", "grade"]].assign(date=lambda t: t["date"].map(nxt)).dropna(subset=["date"])
    prev = prev.rename(columns={"grade": "before"})
    moved = graded[["sid", "date", "grade"]].merge(prev, on=["sid", "date"])
    return {"base": base, "hit": hit, "main": hit["S"] - base, "s_d": hit["S"] - hit["D"],
            "ex_s_all": mean_ex["S"] - x.groupby("date")["ex"].mean(),
            "coverage": x["grade"].notna().mean() * 100 if len(x) else np.nan,
            "changed": (moved["grade"] != moved["before"]).groupby(moved["date"]).mean() * 100,
            "adv_s_all": adv, "n": graded.groupby("date").size().reindex(base.index, fill_value=0),
            "horizon": horizon}


def summarise(ev: dict) -> tuple[dict, dict]:
    """One-line summary: main metric and pass, guardrails, share beating by grade. Newey-West lag = horizon (windows of
    adjacent rating dates overlap by h-1 months).
    Returns (numbers, checks)."""
    main, lags = ev["main"], ev.get("horizon", NW_LAGS)
    split = _split()
    old, new = main[main.index < split].mean(), main[main.index >= split].mean()
    r = {"main": main.mean(), "main_t": newey_west_t(main, lags), "08-20": old, "21+": new,
         "base": ev["base"].mean(), **{g: ev["hit"][g].mean() for g in GRADES},
         "S-D": ev["s_d"].mean(), "S-D_t": newey_west_t(ev["s_d"], lags),
         "ex_S-all": ev["ex_s_all"].mean(), "ex_S-all_t": newey_west_t(ev["ex_s_all"], lags),
         "changed": ev["changed"].mean(), "coverage": ev["coverage"], "adv_S/all": ev["adv_s_all"].median()}
    checks = {CHECKS[0]: bool(r["main"] > 0 and r["main_t"] >= 2),
              CHECKS[1]: bool(old > 0 and new > 0),
              CHECKS[2]: bool(r["ex_S-all_t"] > -2),
              CHECKS[3]: bool(r["changed"] < MAX_CHANGED)}
    r["过线"] = "是" if checks[CHECKS[0]] and checks[CHECKS[1]] else "否"
    r["护栏"] = "正常" if checks[CHECKS[2]] and checks[CHECKS[3]] else "破了"
    return r, checks


def random_grading(d: pd.DataFrame, draws: int = RANDOM_DRAWS, seed: int = 0, cuts=CUTS,
                   horizon: int = 12) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Random baseline: draws random gradings. For each draw: main metric, its t, the two segments, S minus D; and the
    share beating by grade (averaged over rating dates).
    Returns (a table with one row per draw, a table of per-grade shares per draw)."""
    rng = np.random.default_rng(seed)
    d = _with_answer(d, np.zeros(len(d)), horizon)[0]
    dates, mains, s_ds, per_grade = [], [], [], []
    for day, g in d.groupby("date"):
        beat = g[answer_cols(horizon)[0]].to_numpy() * 100
        n = len(beat)
        frac = rng.random((draws, n)).argsort(axis=1).argsort(axis=1) / n
        grade = (frac[:, :, None] >= np.asarray(cuts)[None, None, :] - 1e-12).sum(axis=2)
        share = np.stack([np.nanmean(np.where(grade == k, beat, np.nan), axis=1) for k in range(5)], axis=1)
        dates.append(day)
        mains.append(share[:, 0] - beat.mean())
        s_ds.append(share[:, 0] - share[:, 4])
        per_grade.append(share)
    mains, s_ds = np.array(mains).T, np.array(s_ds).T                      # draws x rating dates
    dates = pd.to_datetime(np.array(dates))
    old, new = dates < _split(), dates >= _split()
    out = pd.DataFrame({"main": mains.mean(axis=1), "main_t": [newey_west_t(x, horizon) for x in mains],
                        "08-20": mains[:, old].mean(axis=1) if old.any() else np.nan,
                        "21+": mains[:, new].mean(axis=1) if new.any() else np.nan,
                        "S-D": s_ds.mean(axis=1)})
    grades = pd.DataFrame(np.array(per_grade).mean(axis=0), columns=GRADES)   # draws x grades
    return out, grades


def to_evaluation(ev: dict, grid: str = "M") -> dict:
    """Result of evaluate -> contents of evaluation.json (horizon, grid, summary, monthly, yearly).
    Percentage points keep two decimals, shares keep one; values that cannot be computed are null."""
    r, checks = summarise(ev)
    summary = {"main": _num(r["main"]), "main_t": _num(r["main_t"]), "main_2008_2020": _num(r["08-20"]),
               "main_2021": _num(r["21+"]), "s_d": _num(r["S-D"]), "s_d_t": _num(r["S-D_t"]),
               "ex_s_t": _num(r["ex_S-all_t"]), "changed": _num(r["changed"], 1), "coverage": _num(r["coverage"], 1),
               "passed": bool(checks[CHECKS[0]] and checks[CHECKS[1]]), "checks": checks}
    monthly = []
    for day in ev["base"].index:
        row = {"date": pd.Timestamp(day).date().isoformat(), "base": _num(ev["base"][day]),
               **{g: _num(ev["hit"].at[day, g]) for g in GRADES}, "main": _num(ev["main"][day]),
               "s_d": _num(ev["s_d"][day]), "n": int(ev["n"].get(day, 0)),
               "changed": _num(ev["changed"].get(day, np.nan), 1)}
        monthly.append(row)
    years = pd.DatetimeIndex(ev["main"].index).year
    yearly = [{"year": int(y), "main": _num(ev["main"][years == y].mean()), "s_d": _num(ev["s_d"][years == y].mean())}
              for y in sorted(set(years))]
    return {"horizon": int(ev["horizon"]), "grid": grid, "summary": summary, "monthly": monthly, "yearly": yearly}


def _num(v, digits: int = 2):
    """Numbers in JSON: missing values and infinities are null."""
    if v is None:
        return None
    v = float(v)
    return round(v, digits) if np.isfinite(v) else None
