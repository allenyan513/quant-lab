"""Extra rules for the short-term grades."""
import numpy as np
import pandas as pd

import short_ruler as S                         # research/02_grades_short/ (on the path: pyproject.toml pythonpath)


def _u(months=6, n=40, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for m in range(months):
        roic, ey = rng.normal(size=n), rng.normal(size=n)
        for i in range(n):
            rows.append({"date": pd.Timestamp(2020, m + 1, 1), "sid": i, "symbol": f"T{i:02d}", "roic": roic[i],
                         "earnings_yield": ey[i]})
    return pd.DataFrame(rows)


def test_v4_score_matches_model():
    from quantlab import models
    long_v4 = models.get("v4")
    u = _u()
    s = S.v4_score(u)
    one = u[u["date"] == u["date"].iloc[0]].set_index("sid")
    want, _ = long_v4.score(one)
    np.testing.assert_allclose(s[u["date"] == u["date"].iloc[0]].to_numpy(), want.to_numpy())


def test_closeness_to_v4():
    u = _u()
    f = pd.DataFrame({"same": S.v4_score(u), "noise": np.random.default_rng(1).normal(size=len(u))}, index=u.index)
    c = S.closeness_to_v4(u, f)
    assert c.loc["same", "rank_corr"] == 1.0 and c.loc["same", "S_in_v4_S"] == 100.0
    assert abs(c.loc["noise", "rank_corr"]) < 0.3 and c.loc["noise", "S_in_v4_S"] < 50


def test_candidates_and_choose():
    res = pd.DataFrame([
        {"factor": "a", "horizon": 1, "main": 2.0, "main_t": 2.5, "passed": True, "changed": 50.0},
        {"factor": "a", "horizon": 3, "main": 1.5, "main_t": 3.0, "passed": True, "changed": 20.0},
        {"factor": "b", "horizon": 1, "main": 3.0, "main_t": 4.0, "passed": True, "changed": 10.0},
        {"factor": "b", "horizon": 3, "main": -0.5, "main_t": -0.3, "passed": False, "changed": 10.0},
        {"factor": "c", "horizon": 1, "main": 2.0, "main_t": 2.2, "passed": True, "changed": 10.0},
        {"factor": "c", "horizon": 3, "main": 1.0, "main_t": 2.1, "passed": True, "changed": 40.0},   # grade change > 100/3
        {"factor": "a", "horizon": 12, "main": 9.0, "main_t": 9.0, "passed": True, "changed": 1.0},   # long-term ones do not count
    ])
    overlap = pd.DataFrame({"rank_corr": [0.2, 0.1, 0.9], "S_in_v4_S": [10.0, 5.0, 20.0]}, index=["a", "b", "c"])
    cand = S.candidates(res, overlap)
    assert len(cand) == 6
    got = cand.set_index(["factor", "horizon"])["candidate"]
    assert got[("a", 1)] and got[("a", 3)]
    assert not got[("b", 1)]                                     # at another h it is <= 0
    assert not got[("c", 1)]                                     # too similar to v4
    assert list(S.choose(cand)[["factor", "horizon"]].itertuples(index=False, name=None)) == [("a", 3), ("a", 1)]
    assert S.max_changed(1) == 100 and S.max_changed(3) == 100 / 3
