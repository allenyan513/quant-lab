"""Features of the short-term signal (research/02_grades_short/tech.py)."""
import numpy as np
import pandas as pd
import pytest

import tech as T                                  # research/02_grades_short/ (on the path: pyproject.toml pythonpath)


def _data(days=320, names=6, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=days)
    close = pd.DataFrame(50 * np.exp(rng.normal(0, 0.02, (days, names)).cumsum(axis=0)), index=idx)
    volume = pd.DataFrame(rng.uniform(1e6, 5e6, (days, names)), index=idx)
    return close, volume


def test_no_lookahead():
    """Change the prices and turnover from day k on: features on day k and earlier do not change at all (row k only uses
    k-1)."""
    close, volume = _data()
    k = 300
    a = T.technical(close, volume)
    close2, volume2 = close.copy(), volume.copy()
    close2.iloc[k:] *= 3.0
    volume2.iloc[k:] *= 7.0
    b = T.technical(close2, volume2)
    assert set(a) == set(b) and len(a) >= 18
    for name in a:
        pd.testing.assert_frame_equal(a[name].iloc[: k + 1], b[name].iloc[: k + 1], check_exact=False, rtol=1e-12, obj=name)
        assert a[name].iloc[k].notna().all(), name


def test_values():
    close, volume = _data()
    f = T.technical(close, volume)
    day, sid = close.index[310], 2
    assert f["ret_5d"].loc[day, sid] == pytest.approx(close[sid].iloc[309] / close[sid].iloc[304] - 1)
    assert f["high_52w"].loc[day, sid] == pytest.approx(close[sid].iloc[309] / close[sid].iloc[309 - 251: 310].max() - 1)
    assert f["volume_1d"].loc[day, sid] == pytest.approx(volume[sid].iloc[309] / volume[sid].iloc[250:310].median())
    r = T.rsi(close)
    assert ((r.dropna() >= 0) & (r.dropna() <= 100)).all().all()
    up = pd.DataFrame({0: np.arange(1.0, 40.0)})                     # keeps rising: RSI = 100
    assert T.rsi(up)[0].iloc[-1] == pytest.approx(100)


def test_percentile_carry_stack():
    idx = pd.bdate_range("2021-01-01", periods=10)
    x = pd.DataFrame({1: np.arange(10.0), 2: -np.arange(10.0)}, index=idx)
    p = T.own_history_percentile(x, window=5, min_periods=3)
    assert p[1].iloc[-1] == 1.0 and p[2].iloc[-1] == pytest.approx(0.2) and p.iloc[:2].isna().all().all()
    monthly = pd.DataFrame({"date": [idx[0], idx[5]], "sid": [1, 1], "roic": [0.1, 0.3]})
    wide = T.carry_forward(monthly, "roic", idx, [1, 2], limit=3)
    assert wide[1].iloc[3] == 0.1 and np.isnan(wide[1].iloc[4]) and wide[1].iloc[7] == 0.3 and wide[2].isna().all()
    universe = pd.DataFrame({1: [True] * 10, 2: [False] * 9 + [True]}, index=idx)
    long = T.stack({"x": x, "roic": wide}, universe, every=3, first=idx[0])
    assert list(long["date"].unique()) == list(idx[::3]) and len(long) == 5
    last = long[(long["date"] == idx[9]) & (long["sid"] == 2)].iloc[0]
    assert last["x"] == -9.0 and np.isnan(last["roic"])
