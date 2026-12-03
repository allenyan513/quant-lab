"""Research flow of the short-term trading signal (research/02_grades_short/short_signal.py) and the random baseline
(daily.random_baseline)."""
import numpy as np
import pandas as pd
import pytest

from quantlab.research import daily as DY
import short_signal as SS                      # research/02_grades_short/ (on the path: pyproject.toml pythonpath)

pytest.importorskip("lightgbm")
SMALL = dict(SS.TREES, min_data_in_leaf=20, num_threads=1)


def _frame(seed=0, names=40):
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2019-01-01", "2021-12-31")
    d = pd.DataFrame({"date": np.repeat(days, names), "sid": np.tile(np.arange(names), len(days))})
    d["x"] = rng.normal(size=len(d)).astype("float32")
    d["y"] = (d["x"] * 0.5 + rng.normal(size=len(d))).groupby(d["date"]).rank(pct=True).astype("float32")
    d["dn"] = d["date"].map(pd.Series(np.arange(len(days)), index=days)).to_numpy()
    return d, days


def test_walk_forward_never_sees_the_test_year():
    """Change all answers from 2021 on, and add those of the last `horizon` days at year end (their answers are only
    revealed in 2021): not one 2021 score changes."""
    d, days = _frame()
    a = SS.walk_forward(d, ["x"], days, horizon=7, trees=SMALL, rounds=20, first_test=2020)
    assert a[d["date"].dt.year == 2019].isna().all() and a[d["date"].dt.year >= 2020].notna().all()
    first_2021 = int(np.searchsorted(days, np.datetime64("2021-01-01")))
    changed = d.copy()
    changed.loc[changed["dn"] >= first_2021 - 7, "y"] = 0.0
    b = SS.walk_forward(changed, ["x"], days, horizon=7, trees=SMALL, rounds=20, first_test=2020)
    y2021 = d["date"].dt.year == 2021
    assert np.allclose(a[y2021], b[y2021])
    assert np.corrcoef(a[y2021], d.loc[y2021, "x"])[0, 1] > 0.9          # learned that larger x is better
    other = SS.walk_forward(d, ["x"], days, horizon=7, phase=1, trees=SMALL, rounds=20, first_test=2020)
    assert not np.allclose(a[y2021], other[y2021])                         # a different batch of training days gives a different model


def test_random_baseline_is_centred_on_zero():
    rng = np.random.default_rng(1)
    idx = pd.bdate_range("2020-06-01", periods=260)
    px = pd.DataFrame(100 * np.exp(rng.normal(0, 0.02, (260, 80)).cumsum(axis=0)), index=idx)
    universe = pd.DataFrame(True, index=idx, columns=px.columns)
    r = DY.random_baseline(universe, px, None, 3, draws=60, min_names=20)
    assert len(r) == 60 and {"main", "main_t", "ex_S", "ex_D", "S-D", "过线"} <= set(r.columns)
    assert abs(r["main"].mean()) < 0.5 and abs(r["ex_S"].mean()) < 0.1 and r["main"].std() > 0
    again = DY.random_baseline(universe, px, None, 3, draws=60, min_names=20)
    pd.testing.assert_frame_equal(r, again)                                # same seed, same result


def test_build_dataset_on_fixture(store):
    """A dataset can be built on the fake data: the features come only from tech and the monthly features table, y is that
    day's rank. Fake data without a features table is skipped."""
    if not store.has("features"):
        pytest.skip("The fake data has no features table")
    data = SS.build_dataset(store, first="2020-06-01", history_from="2019-01-01")
    d = data.d
    assert len(d) and set(data.features) & {"rsi_14", "volume_5d", "ey_own_pct", "roic"} == {"rsi_14", "volume_5d", "ey_own_pct", "roic"}
    assert not set(data.market) & set(data.features) and set(data.market) <= set(d.columns)
    assert d["y"].between(0, 1).all() and d.groupby("date")["y"].max().eq(1.0).all()
    wide = SS.to_wide(data, d["y"])
    row = d.iloc[len(d) // 2]
    assert wide.loc[row["date"], row["sid"]] == pytest.approx(row["y"])


def test_dataset_reads_the_production_features(store):
    """The new dataset reads the daily grid of the features table directly: rows = that day's stock pool, features
    identical to the features table, fwd is the return over the next `horizon` days."""
    from quantlab.data.portal import DataPortal
    data = SS.dataset(store, horizon=3, first="2024-06-01", features=("roic", "rsi_14"))
    d = data.d
    assert list(data.features) == ["roic", "rsi_14"] and len(d) > 0
    day = d["date"].iloc[len(d) // 2]
    want = DataPortal(store, as_of=None).features(on=day.date(), grid="D", names=["roic", "rsi_14"])
    got = d[d["date"] == day].set_index("sid").sort_index()
    assert list(got.index) == list(want.index)                                   # that day's stock pool, not one more or one fewer
    np.testing.assert_allclose(got["roic"], want["roic"].astype("float32"), equal_nan=True)
    sid = got.index[0]
    px = data.px[sid]
    i = px.index.get_loc(day)
    assert got.loc[sid, "fwd"] == pytest.approx(px.iloc[i + 3] / px.iloc[i] - 1)
    assert d["y"].between(0, 1).all() and d.groupby("date")["y"].max().eq(1.0).all()
    assert d["date"].max() <= data.days[-4]                                      # the last few days whose answers are not revealed are dropped
    with pytest.raises(KeyError, match="has no columns"):
        SS.dataset(store, features=("roic", "no_such_feature"))
