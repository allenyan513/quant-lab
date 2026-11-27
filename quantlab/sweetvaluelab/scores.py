"""Version scores: once the answer is known, published grades are checked against real price moves (Allen 2026-11-25:
the console must show how accurate each version is).

    precompute(conn, store)   called by the daily pipeline and ql versions score: compute the newly known answers and
                              store them in version_scores (sql/037)
    summary(rows, horizon)    called by the console's version page: key numbers over a period, cumulative IC, returns
                              per grade

One row = one version, one grading day, one horizon h (trading days, the registry's score_horizons):
- answer: total return from the close on the grading day to the close h trading days later (fully adjusted, last price
  carried after delisting), same definition as the research panel (panel.py).
- rank_ic: rank correlation (Spearman) between rank and the real return. 1 = perfect, 0 = like random, negative =
  backwards.
- grade_ret / beat: mean return and share beating SPY per grade, plus all (everything graded).
- live: published on or before the grading day (US Eastern), i.e. real time; false = history backfilled afterwards
  (ql versions release, ql grades backfill).
- in_sample: days the training saw (the model module's TRAINED_THROUGH); those scores don't count and are drawn grey.

This is one of the places allowed to look ahead (rule 1): the answer needs prices after the grading day, so it uses
DataPortal(store, as_of=None). Published grades never change and prices are only appended, so nothing computed is
computed again.
"""
import bisect
import json
from datetime import date

import numpy as np
import pandas as pd

from quantlab.core import NY
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.research.grading import newey_west_t
from quantlab.research.panel import BENCHMARK, DAYS_PER_MONTH, MONTHLY_CAP
from quantlab.sweetvaluelab import products as registry

GRADES = ("S", "A", "B", "C", "D")
SEGMENTS = ("all", "history", "live")         # everything / backfilled history / since going live


def trained_through(version: str) -> date | None:
    """TRAINED_THROUGH from the model module; None for old QC-era versions (no module) and rule-based models."""
    from quantlab import models
    try:
        return getattr(models.get(version), "TRAINED_THROUGH", None)
    except (KeyError, ModuleNotFoundError):
        return None


def _ahead(days: list[date], d: date, h: int) -> date | None:
    """The h-th trading day after d in the data; None if the data has not reached it (answer not known yet).
    Uses only trading days in the data, not the calendar ahead: a 12-month horizon would run past the exchange
    calendar's range."""
    i = bisect.bisect_right(days, d) + h - 1
    return days[i] if i < len(days) else None


def due(conn, portal: DataPortal, products=None) -> list[dict]:
    """What to compute: for strategies in the registry, published real runs (not tests), per horizon, not computed yet
    and with the answer known."""
    products = list(products or registry.keys())
    days = portal.sessions()
    runs = conn.execute("select product, model_version, as_of, published_at from job_runs where published_seq is not null "
                        "and role <> 'test' and product = any(%s) order by as_of", (products,)).fetchall()
    done = {(r["product"], r["model_version"], r["as_of"], r["horizon"]) for r in conn.execute(
        "select product, model_version, as_of, horizon from version_scores where product = any(%s)", (products,))}
    out = []
    for r in runs:
        for h in registry.get(r["product"]).score_horizons:
            if (r["product"], r["model_version"], r["as_of"], h) in done:
                continue
            if _ahead(days, r["as_of"], h):
                out.append({**r, "horizon": h})
    return out


def compute(store: Store, todo: list[dict], rows_of) -> list[dict]:
    """todo (from due) -> rows to store. rows_of(as_of, version) -> {ticker: {grade, rank}} (the published grades)."""
    if not todo:
        return []
    portal = DataPortal(store, as_of=None)
    graded = {}
    for key in dict.fromkeys((t["as_of"], t["model_version"]) for t in todo):
        rows = rows_of(*key)
        sids = portal.at(key[0]).sids(list(rows))                  # the ticker map on the grading day (as in evaluate.read_grades)
        graded[key] = pd.DataFrame([{"sid": sids[t], "grade": r["grade"], "rank": r["rank"]}
                                    for t, r in rows.items() if t in sids.index and r["grade"]],
                                   columns=["sid", "grade", "rank"])
    spy = int(portal.sids([BENCHMARK])[BENCHMARK])
    need = sorted({int(s) for g in graded.values() for s in g["sid"]} | {spy})
    first = min(t["as_of"] for t in todo)
    px = portal.prices(need, ("close",), first=first, adjust="total")["close"].unstack("sid").sort_index().ffill()
    px.index = pd.to_datetime(px.index)
    days, out = portal.sessions(), []
    for t in todo:
        g = graded[(t["as_of"], t["model_version"])]
        h = t["horizon"]
        ahead = _ahead(days, t["as_of"], h)
        at, later = pd.Timestamp(t["as_of"]), pd.Timestamp(ahead) if ahead else None
        if later is None or at not in px.index or later not in px.index:
            continue
        cap = MONTHLY_CAP * max(1, h / DAYS_PER_MONTH)
        ret_all = (px.loc[later] / px.loc[at] - 1).clip(upper=cap)
        spy_ret = float(ret_all.get(spy, np.nan))
        d = g.assign(ret=g["sid"].map(ret_all)).dropna(subset=["ret"])
        out.append({**{k: t[k] for k in ("product", "model_version", "as_of", "horizon")},
                    **_measure(d, spy_ret),
                    "live": t["published_at"].astimezone(NY).date() <= t["as_of"],
                    "in_sample": bool((tt := trained_through(t["model_version"])) and t["as_of"] <= tt),
                    "spy_ret": spy_ret, "data_version": store.version})
    return out


def _measure(d: pd.DataFrame, spy_ret: float) -> dict:
    """One grading day: n, rank_ic, mean return and share beating SPY per grade. d: sid, grade, rank, ret."""
    if len(d) < 2:
        return {"n": len(d), "rank_ic": None, "grade_ret": {}, "beat": {}}
    # Spearman = Pearson on ranks. pandas' method="spearman" needs scipy, which the production image doesn't install
    ok = d["rank"].notna() & d["ret"].notna()
    ic = (-d.loc[ok, "rank"].astype(float)).rank().corr(d.loc[ok, "ret"].rank())
    beat = d["ret"] > spy_ret
    by = d.groupby("grade")
    return {"n": len(d), "rank_ic": None if np.isnan(ic) else float(ic),
            "grade_ret": {**{k: float(v) for k, v in by["ret"].mean().items()}, "all": float(d["ret"].mean())},
            "beat": {**{k: float(v) for k, v in beat.groupby(d["grade"]).mean().items()}, "all": float(beat.mean())}}


def save(conn, rows: list[dict]) -> int:
    with conn.cursor() as cur:
        cur.executemany(
            "insert into version_scores (product, model_version, as_of, horizon, live, in_sample, n, rank_ic, grade_ret, "
            "beat, spy_ret, data_version) values (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s) "
            "on conflict do nothing",
            [(r["product"], r["model_version"], r["as_of"], r["horizon"], r["live"], r["in_sample"], r["n"], r["rank_ic"],
              json.dumps(r["grade_ret"]), json.dumps(r["beat"]), r["spy_ret"], r["data_version"]) for r in rows])
    return len(rows)


def precompute(conn, store: Store, products=None) -> int:
    """Compute and store everything whose answer just became known. Returns the number of rows stored."""
    from quantlab.sweetvaluelab import store as grade_store
    todo = due(conn, DataPortal(store, as_of=None), products)
    return save(conn, compute(store, todo, lambda as_of, v: grade_store.rows_of(conn, as_of, v)))


def load(conn, product: str, version: str | None = None) -> list[dict]:
    where, args = ["product = %s"], [product]
    if version:
        where.append("model_version = %s")
        args.append(version)
    return conn.execute("select model_version, as_of, horizon, live, in_sample, n, rank_ic, grade_ret, beat, spy_ret "
                        f"from version_scores where {' and '.join(where)} order by as_of", args).fetchall()


# -- summaries (for the console) --

def _t(x: pd.Series, horizon: int) -> float | None:
    """Newey-West t of the mean. Answer windows of adjacent grading days overlap by h-1 days, so lags = h-1, but no
    more than a quarter of the sample size."""
    x = x.dropna()
    t = newey_west_t(x, lags=max(1, min(horizon - 1, len(x) // 4))) if len(x) else np.nan
    return None if np.isnan(t) else float(t)


def _num(v) -> float | None:
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)


def summary(rows: list[dict], horizon: int, segment: str = "all", recent: int | None = None) -> dict:
    """Scores of one version at one horizon. rows: from load (this version only).
    segment: all / history (backfilled history) / live (since going live). recent: only the last few counted grading
    days. Counted = not a day the training saw; the cumulative IC line also draws those (marked in_sample), but they are
    left out of the key numbers."""
    if segment not in SEGMENTS:
        raise ValueError(f"segment must be one of {SEGMENTS}")
    rows = [r for r in rows if r["horizon"] == horizon and r["rank_ic"] is not None
            and (segment == "all" or r["live"] == (segment == "live"))]
    counted = [r for r in rows if not r["in_sample"]]
    if recent:
        counted = counted[-recent:]
        rows = [r for r in rows if not r["in_sample"] and r["as_of"] >= counted[0]["as_of"]] if counted else []
    ic = pd.Series([r["rank_ic"] for r in counted], dtype=float)
    spread = pd.Series([r["grade_ret"].get("S", np.nan) - r["grade_ret"].get("D", np.nan) for r in counted], dtype=float)
    beat = pd.Series([r["beat"].get("S", np.nan) - r["beat"].get("all", np.nan) for r in counted], dtype=float)
    cum, points = 0.0, []
    for r in rows:
        cum += r["rank_ic"]
        points.append({"as_of": r["as_of"], "ic": r["rank_ic"], "cum": cum, "in_sample": r["in_sample"], "live": r["live"]})
    grades = {g: _num(pd.Series([r["grade_ret"].get(g) for r in counted], dtype=float).mean())
              for g in (*GRADES, "all")} if counted else {}
    return {"horizon": horizon, "segment": segment, "days": len(counted), "in_sample_days": len(rows) - len(counted),
            "first": counted[0]["as_of"] if counted else None, "last": counted[-1]["as_of"] if counted else None,
            "ic_mean": _num(ic.mean()), "ic_t": _t(ic, horizon), "ic_positive": _num((ic > 0).mean()),
            "spread": _num(spread.mean()), "spread_t": _t(spread, horizon),
            "beat": _num(beat.mean()), "beat_t": _t(beat, horizon), "grades": grades, "points": points}
