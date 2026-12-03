"""The ruler: a hand-made small panel, hand-computed Newey-West examples, the random baseline, the format of
evaluation.json,
and number-by-number comparison with the old code (legends/)."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quantlab.research import grading as G

LEGENDS = Path(__file__).resolve().parents[2] / "legends" / "qc-lab" / "quantconnect" / "00_research" / "grading.py"
for _up in Path(__file__).resolve().parents:                    # no legends/ in the worktree: look up for the main repo's
    if (_up / "legends").is_dir():
        LEGENDS = _up / "legends" / "qc-lab" / "quantconnect" / "00_research" / "grading.py"
        break


def _small():
    """Two rating dates, ten stocks each. Scores 10..1, so S = rank 1, A = 2-3, B = 4-7, C = 8-9, D = 10.
    First day: S and A beat, the rest do not; the second day is all reversed, and ranks 1 and 2 swap places."""
    rows = []
    for day, flip in ((pd.Timestamp(2020, 1, 2), False), (pd.Timestamp(2020, 2, 3), True)):
        for i in range(10):
            sid = i + 1
            score = 10 - i
            if flip and sid in (1, 2):
                score = {1: 9, 2: 10}[sid]
            beat = float(i < 3) if not flip else float(i >= 3)
            rows.append({"date": day, "sid": sid, "symbol": f"T{sid:02d}", "score": float(score),
                         "beat_12m": beat, "excess_12m": 0.1 if beat else -0.1, "adv_60d": 1e6 * (sid + 1)})
    return pd.DataFrame(rows)


def test_small_panel_by_hand():
    d = _small()
    g = G.assign_grades(d, d["score"])
    day1 = g[d["date"] == pd.Timestamp(2020, 1, 2)].to_numpy()
    assert list(day1) == [0, 1, 1, 2, 2, 2, 2, 3, 3, 4]
    ev = G.evaluate(d, d["score"])
    d1, d2 = pd.Timestamp(2020, 1, 2), pd.Timestamp(2020, 2, 3)
    assert ev["base"][d1] == pytest.approx(30.0) and ev["base"][d2] == pytest.approx(70.0)
    assert ev["main"][d1] == pytest.approx(100 - 30) and ev["main"][d2] == pytest.approx(0 - 70)
    assert ev["s_d"][d1] == pytest.approx(100) and ev["s_d"][d2] == pytest.approx(-100)
    assert ev["hit"].at[d1, "B"] == pytest.approx(0) and ev["hit"].at[d2, "B"] == pytest.approx(100)
    assert ev["changed"][d2] == pytest.approx(20.0)              # ranks 1 and 2 swapped places: S<->A, two of ten changed grade
    assert d1 not in ev["changed"].index
    assert ev["coverage"] == pytest.approx(100.0)
    assert list(ev["n"]) == [10, 10]
    assert ev["ex_s_all"][d1] == pytest.approx(10 - (0.3 * 10 - 0.7 * 10))
    assert ev["adv_s_all"][d1] == pytest.approx(2e6 / np.median([1e6 * (s + 1) for s in range(1, 11)]))


def test_ties_broken_by_symbol():
    d = pd.DataFrame({"date": pd.Timestamp(2020, 1, 2), "sid": range(10), "symbol": list("JIHGFEDCBA"),
                      "score": [1.0] * 10, "beat_12m": 1.0, "excess_12m": 0.0})
    g = G.assign_grades(d, d["score"])
    assert g[d["symbol"] == "A"].iloc[0] == 0 and g[d["symbol"] == "J"].iloc[0] == 4


def test_rows_without_answer_are_left_out():
    d = _small()
    d.loc[d["sid"] == 10, ["beat_12m", "excess_12m"]] = np.nan
    ev = G.evaluate(d, d["score"])
    assert list(ev["n"]) == [9, 9]                                # rows without an answer do not take part in grading


def test_newey_west_by_hand():
    x = np.arange(1, 13, dtype=float)                            # mean 6.5, variance 143/12, first-order autocovariance 107.25/12
    assert G.newey_west_t(x, 0) == pytest.approx(6.5 / np.sqrt(143 / 12 / 12))
    assert G.newey_west_t(x, 1) == pytest.approx(6.5 / np.sqrt((143 / 12 + 107.25 / 12) / 12))
    assert np.isnan(G.newey_west_t(x[:11]))                      # fewer than 12
    assert np.isnan(G.newey_west_t(np.ones(20)))                 # variance is 0


def _panel(months=156, n=50, seed=3):
    """A random panel: one rating date per month from 2010-01. Scores and answers are slightly correlated."""
    rng = np.random.default_rng(seed)
    rows = []
    for m in range(months):
        day = pd.Timestamp(2010 + m // 12, m % 12 + 1, 1)
        score = rng.normal(size=n)
        ex = 0.3 * score + rng.normal(size=n)
        for i in range(n):
            rows.append({"date": day, "m": 2010 * 12 + m, "sid": i, "symbol": f"T{i:03d}", "score": score[i],
                         "excess_12m": ex[i] / 10, "beat_12m": float(ex[i] > 0), "adv_60d": float(rng.uniform(1e6, 1e8))})
    return pd.DataFrame(rows)


def test_summarise_and_evaluation_format():
    d = _panel()
    ev = G.evaluate(d, d["score"])
    r, checks = G.summarise(ev)
    assert r["main"] > 0 and r["main_t"] > 2 and r["过线"] == "是" and r["护栏"] in ("正常", "破了")
    assert list(checks) == list(G.CHECKS)
    out = G.to_evaluation(ev, "M")
    json.dumps(out, allow_nan=False)                             # valid JSON, no NaN
    assert set(out) == {"horizon", "grid", "summary", "monthly", "yearly"}
    assert set(out["summary"]) == {"main", "main_t", "main_2008_2020", "main_2021", "s_d", "s_d_t", "ex_s_t",
                                   "changed", "coverage", "passed", "checks"}
    assert set(out["summary"]["checks"]) == {"main>0,t>=2", "两段都>0", "ex_s_t>-2", "changed<25"}
    m = out["monthly"][1]
    assert set(m) == {"date", "base", "S", "A", "B", "C", "D", "main", "s_d", "n", "changed"}
    assert m["n"] == 50 and m["date"] == "2010-02-01"
    assert out["monthly"][0]["changed"] is None                  # the first rating date has no "previous"
    assert [y["year"] for y in out["yearly"]] == list(range(2010, 2023))
    assert out["summary"]["main"] == pytest.approx(round(r["main"], 2))


def test_random_grading_is_reproducible():
    d = _panel(months=40, n=30)
    a, ga = G.random_grading(d, draws=50, seed=7)
    b, gb = G.random_grading(d, draws=50, seed=7)
    pd.testing.assert_frame_equal(a, b)
    pd.testing.assert_frame_equal(ga, gb)
    c, _ = G.random_grading(d, draws=50, seed=8)
    assert not a["main"].equals(c["main"])
    assert abs(a["main"].mean()) < 3                              # the main metric under random grading is near 0
    assert list(ga.columns) == G.GRADES and len(a) == 50


# -- number-by-number comparison with the old code --


def _old_grading():
    """Load the old grading.py by path (only in this test). Remove the QC import on the first line; it sets the
    matplotlib style on import."""
    import matplotlib
    matplotlib.use("Agg")
    src = LEGENDS.read_text().replace("from AlgorithmImports import *", "")
    ns: dict = {"__name__": "legends_grading"}
    exec(compile(src, str(LEGENDS), "exec"), ns)                  # noqa: S102
    return ns


@pytest.mark.laptop                                                    # the old code draws with matplotlib
@pytest.mark.skipif(not LEGENDS.exists(), reason="No legends/ (not in CI): skip the comparison with the old code")
@pytest.mark.filterwarnings("ignore::RuntimeWarning")            # the old code takes the mean of an empty slice when there is only one segment
def test_same_numbers_as_old_code():
    old = _old_grading()
    d = _panel()
    o = d.rename(columns={"m": "month", "symbol": "ticker", "adv_60d": "adv"})
    ev_old = old["evaluate"](o, o["score"])
    ev_new = G.evaluate(d, d["score"])
    for k in ("base", "main", "s_d", "ex_s_all", "changed", "adv_s_all"):
        np.testing.assert_allclose(ev_new[k].to_numpy(), ev_old[k].to_numpy(), rtol=1e-12, err_msg=k)
    np.testing.assert_allclose(ev_new["hit"].to_numpy(), ev_old["hit"].to_numpy(), rtol=1e-12)
    assert ev_new["coverage"] == ev_old["coverage"]
    r_old, c_old = old["summarise"](ev_old)
    r_new, c_new = G.summarise(ev_new)
    for k in ("main", "main_t", "08-20", "21+", "base", *G.GRADES, "S-D", "ex_S-all", "ex_S-all_t", "changed",
              "coverage", "adv_S/all"):
        assert r_new[k] == pytest.approx(r_old[k], rel=1e-12), k
    assert list(c_new.values()) == list(c_old.values())
    assert (r_new["过线"] == "是") == (r_old["beats baseline"] == "YES")
    assert (r_new["护栏"] == "正常") == (r_old["guardrails"] == "ok")
    for k, kk in ((0, 0), (5, 5)):
        assert old["newey_west_t"](ev_old["main"], k) == pytest.approx(G.newey_west_t(ev_new["main"], kk))
    small = d[d["m"] < 2010 * 12 + 30]
    so = small.rename(columns={"m": "month", "symbol": "ticker"})
    ro, go = old["random_grading"](so, draws=40, seed=1)
    rn, gn = G.random_grading(small, draws=40, seed=1)
    np.testing.assert_allclose(rn["main"], ro["main"], rtol=1e-12)
    np.testing.assert_allclose(rn["S-D"], ro["S-D"], rtol=1e-12)
    np.testing.assert_allclose(gn.to_numpy(), go.to_numpy(), rtol=1e-12)
