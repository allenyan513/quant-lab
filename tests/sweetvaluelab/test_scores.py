"""Version scores (quantlab/sweetvaluelab/scores.py): published grades checked against the real moves that followed.

A real pass: publish 40 grading days on fake data (seed_database), precompute the 1-month (21 trading days) answers;
pick a day and recompute the Rank IC with the research panel (panel.load_panel, a separate answer computation); the
two must agree.
"""
from datetime import date, datetime

import numpy as np
import pytest

from quantlab.core import NY
from quantlab.research.panel import load_panel
from quantlab.sweetvaluelab import scores as live
from quantlab.sweetvaluelab.testing import seed_database


@pytest.fixture
def scored(db, store):
    seed_database(db, store, days=40)
    n = live.precompute(db, store, ["grades"])
    return db, n


def test_precompute_matches_the_research_panel(scored, store):
    db, n = scored
    rows = live.load(db, "grades")
    assert n == len(rows) > 0 and {r["horizon"] for r in rows} <= {21, 63, 252}
    assert {r["model_version"] for r in rows} == {"v4", "v5"}
    assert all(r["live"] for r in rows)                         # the fake data is published the night before each grading day: all live
    assert not any(r["in_sample"] for r in rows)                # v4, v5 have no TRAINED_THROUGH
    r = next(r for r in rows if r["model_version"] == "v4" and r["horizon"] == 21)
    graded = db.execute("select ticker, rank from grades_rows where as_of = %s and model_version = 'v4' "
                        "and grade is not null", (r["as_of"],)).fetchall()
    p = load_panel(store, horizons=(1,), grid="D", first=r["as_of"], last=r["as_of"])
    ret = dict(zip(p["symbol"], p["ret_1m"], strict=True))
    pairs = [(-g["rank"], ret[g["ticker"]]) for g in graded if g["ticker"] in ret and np.isfinite(ret[g["ticker"]])]
    x, y = map(np.array, zip(*pairs, strict=True))
    want = np.corrcoef(x.argsort().argsort(), y.argsort().argsort())[0, 1]
    assert r["n"] == len(pairs) and r["rank_ic"] == pytest.approx(want, abs=1e-9)
    assert set(r["grade_ret"]) == {"S", "A", "B", "C", "D", "all"} and 0 <= r["beat"]["all"] <= 1


def test_precompute_is_idempotent(scored, store):
    db, _ = scored
    assert live.precompute(db, store, ["grades"]) == 0         # nothing computed twice


def _row(day, ic, horizon=7, live_=True, in_sample=False, s=0.02, d=-0.01):
    return {"model_version": "x", "as_of": day, "horizon": horizon, "live": live_, "in_sample": in_sample, "n": 100,
            "rank_ic": ic, "grade_ret": {"S": s, "A": 0, "B": 0, "C": 0, "D": d, "all": 0.005},
            "beat": {"S": 0.6, "all": 0.5}, "spy_ret": 0.0}


def test_summary_counts_only_out_of_sample_days():
    rows = [_row(date(2026, 11, i), 0.5, in_sample=True, live_=False) for i in range(1, 4)]
    rows += [_row(date(2026, 11, i), 0.04, live_=i > 20) for i in range(4, 30)]
    s = live.summary(rows, 7)
    assert (s["days"], s["in_sample_days"], s["first"]) == (26, 3, date(2026, 11, 4))
    assert s["ic_mean"] == pytest.approx(0.04) and s["ic_positive"] == 1.0
    assert s["spread"] == pytest.approx(0.03) and s["beat"] == pytest.approx(0.1)
    assert s["points"][2]["in_sample"] and s["points"][-1]["cum"] == pytest.approx(1.5 + 26 * 0.04)  # the greyed-out part of the line counts too
    assert s["grades"]["S"] == pytest.approx(0.02)
    assert live.summary(rows, 7, "live")["days"] == 9 and live.summary(rows, 7, "history")["days"] == 17
    assert live.summary(rows, 7, recent=5)["days"] == 5 and live.summary(rows, 21)["days"] == 0
    with pytest.raises(ValueError):
        live.summary(rows, 7, "oops")


def test_live_means_published_before_the_grading_day(db, store):
    """Published the night before the grading day is live; backfilled later (published after the grading day) is
    not."""
    seed_database(db, store, days=40)
    day = db.execute("select min(as_of) as d from job_runs where product = 'grades'").fetchone()["d"]
    db.execute("update job_runs set published_at = %s where as_of = %s and model_version = 'v5'",
               (datetime(2026, 11, 22, 12, tzinfo=NY), day))                 # v5 was backfilled later for this day
    live.precompute(db, store, ["grades"])
    got = {(r["model_version"], r["as_of"]): r["live"] for r in live.load(db, "grades") if r["horizon"] == 21}
    assert got[("v4", day)] is True and got[("v5", day)] is False


def test_ahead_stops_at_the_end_of_the_data():
    days = [date(2026, 11, d) for d in (20, 23, 24, 25)]
    assert live._ahead(days, date(2026, 11, 20), 2) == date(2026, 11, 24)
    assert live._ahead(days, date(2026, 11, 21), 1) == date(2026, 11, 23)       # works on a non-trading day too
    assert live._ahead(days, date(2026, 11, 24), 2) is None                      # data not there yet: answer not known (don't extrapolate the calendar)


def test_scores_run_without_scipy(db, store, monkeypatch):
    """The production image has no scipy (it is only pulled in by dev tools); the scores step must not need it."""
    import sys
    monkeypatch.setitem(sys.modules, "scipy", None)            # any `import scipy` now raises ImportError
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    seed_database(db, store, days=40)
    assert live.precompute(db, store, ["grades"]) > 0
    assert any(r["rank_ic"] is not None for r in live.load(db, "grades"))
