"""How to measure signals rated daily and held a few days (quantlab/research/daily.py)."""
import numpy as np
import pandas as pd
import pytest

from quantlab.research import daily as DY


def _data(days=40, names=60, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-12-01", periods=days)
    px = pd.DataFrame(100 * np.exp(rng.normal(0, 0.02, (days, names)).cumsum(axis=0)), index=idx)
    bench = pd.Series(100 * np.exp(rng.normal(0, 0.01, days).cumsum()), index=idx)
    signal = pd.DataFrame(rng.normal(size=(days, names)), index=idx)
    universe = pd.DataFrame(rng.random((days, names)) > 0.1, index=idx)
    return signal, universe, px, bench


def test_matches_the_slow_way():
    """Same as computing day by day with pandas: share of the top 10% / bottom 10% beating, the mean excess, each minus
    the stock pool's."""
    signal, universe, px, bench = _data()
    h = 3
    got = DY.top_bottom(signal, universe, px, bench, h, min_names=20)
    assert len(got) == len(px) - h
    for i in (0, 7, len(px) - h - 1):
        day = px.index[i]
        ex = (px.iloc[i + h] / px.iloc[i] - 1) - (bench.iloc[i + h] / bench.iloc[i] - 1)
        ok = universe.iloc[i]
        s, ex = signal.iloc[i][ok], ex[ok]
        k = round(len(s) * 0.1)
        hi, lo = s.nlargest(k).index, s.nsmallest(k).index
        beat = ex > 0
        assert got.loc[day, "main"] == pytest.approx((beat[hi].mean() - beat.mean()) * 100)
        assert got.loc[day, "d_main"] == pytest.approx((beat[lo].mean() - beat.mean()) * 100)
        assert got.loc[day, "ex_s"] == pytest.approx((ex[hi].mean() - ex.mean()) * 100)
        assert got.loc[day, "base"] == pytest.approx(beat.mean() * 100)


def test_perfect_signal_and_missing():
    """The signal is the future return: S all beat, D all lose. Those without a score do not take part; days with too
    few stocks are skipped."""
    signal, universe, px, bench = _data()
    h = 2
    future = px.shift(-h) / px - 1
    got = DY.top_bottom(future, universe, px, bench, h, min_names=20)
    assert (got["main"] > 0).all() and (got["d_main"] < 0).all() and (got["ex_s"] > got["ex_d"]).all()
    assert DY.top_bottom(future, universe, px, bench, h, min_names=1000).empty
    r = DY.summarise(got, h)
    assert r["main"] > 0 and r["D"] < 0 and r["08-20"] > 0 and r["21+"] > 0 and r["过线"]


def test_against_the_pool():
    """bench=None: compare with the median of that day's stock pool. Share of S above the median - the share of all (the
    share of all is about 50%)."""
    signal, universe, px, _ = _data()
    h = 3
    got = DY.top_bottom(signal, universe, px, None, h, min_names=20)
    i = 5
    ok = universe.iloc[i]
    r = (px.iloc[i + h] / px.iloc[i] - 1)[ok]
    s = signal.iloc[i][ok]
    hi = s.nlargest(round(len(s) * 0.1)).index
    beat = r > r.median()
    assert got["main"].iloc[i] == pytest.approx((beat[hi].mean() - beat.mean()) * 100)
    assert got["ex_s"].iloc[i] == pytest.approx((r[hi].mean() - r.mean()) * 100)
    assert got["base"].between(45, 50).all()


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
