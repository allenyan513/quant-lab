"""Technical features of the short-term signal (quantlab/features/technical.py): checked one by one against the research
prototype, kept below as `_prototype` (it was research/02_grades_short/tech.py, removed with research/ on 2026-12-07)."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantlab.data.portal import DataPortal
from quantlab.features import technical  # noqa: F401
from quantlab.features.api import build_features, inputs
from quantlab.features.registry import FEATURES, Inputs
from quantlab.testing import cases as K

ON = date(2024, 6, 3)
NAMES = ["ret_1d", "ret_3d", "ret_5d", "ret_10d", "ret_63d", "rsi_14", "rsi_5", "ma_20", "ma_50", "ma_200",
         "high_52w", "range_20d", "vol_20d", "vol_60d", "volume_1d", "volume_5d", "down_volume_10d"]
YEAR = 252


def _rsi(close, n):
    """Wilder's RSI (0-100), as the prototype computed it. No shift."""
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    down = (-d.clip(upper=0)).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    return 100 * up / (up + down)


def _prototype(close, dollar_volume):
    """The research prototype on full-history wide tables (rows = trading days, columns = sid): {name: wide table},
    each shifted by one row, so row D uses data up to the D-1 close."""
    ret = close.pct_change(fill_method=None)
    f = {f"ret_{n}d": close / close.shift(n) - 1 for n in (1, 3, 5, 10, 21, 63)}
    f["mom_12_1"] = close.shift(21) / close.shift(YEAR) - 1
    f["rsi_14"], f["rsi_5"] = _rsi(close, 14), _rsi(close, 5)
    for n in (20, 50, 200):
        f[f"ma_{n}"] = close / close.rolling(n, min_periods=n).mean() - 1
    f["high_52w"] = close / close.rolling(YEAR, min_periods=120).max() - 1
    low, high = close.rolling(20, min_periods=15).min(), close.rolling(20, min_periods=15).max()
    f["range_20d"] = (close - low) / (high - low).where(high > low)
    f["vol_20d"] = ret.rolling(20, min_periods=15).std()
    f["vol_60d"] = ret.rolling(60, min_periods=40).std()
    usual = dollar_volume.rolling(60, min_periods=40).median()
    f["volume_1d"] = dollar_volume / usual.where(usual > 0)
    f["volume_5d"] = dollar_volume.rolling(5, min_periods=3).mean() / usual.where(usual > 0)
    down_days = dollar_volume.where(ret < 0, 0.0).rolling(10, min_periods=7).sum()
    f["down_volume_10d"] = down_days / dollar_volume.rolling(10, min_periods=7).sum().where(lambda t: t > 0)
    return {k: v.shift(1) for k, v in f.items()}


def _base(sids):
    return pd.DataFrame({"market_cap": 1e9}, index=pd.Index(sids, name="sid"))


def _random(days=400, names=8, seed=0, holes=True):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=days)
    close = pd.DataFrame(50 * np.exp(rng.normal(0, 0.02, (days, names)).cumsum(axis=0)), index=idx)
    volume = pd.DataFrame(rng.uniform(1e6, 5e6, (days, names)), index=idx)
    if holes:
        close.iloc[:330, 1] = np.nan                    # newly listed: only 70 days
        close.iloc[380:384, 2] = np.nan                 # suspended for 4 days in the middle
        volume.iloc[380:384, 2] = np.nan
        volume.iloc[390:, 3] = 0.0                      # no trades in the last 10 days
        close.iloc[350:, 4] = 7.0                       # price never moves
        close.iloc[:260, 5] = np.nan                    # 140 days: not enough for the 200-day moving average, enough for the minimum days of the one-year high
    return close, volume


@pytest.mark.parametrize("day", [399, 395, 388, 383])
def test_matches_research_prototype(day):
    """The prototype computes everything on the full history and then takes one row; the feature takes only the latest
    253 bars to compute the last day. The two sides are checked number by number."""
    close, volume = _random()
    want = _prototype(close, volume)                   # row day+1 uses data up to row day
    x = Inputs(ON, _base(close.columns), None, close.iloc[: day + 1].iloc[-253:], volume.iloc[: day + 1].iloc[-60:])
    for name in NAMES:
        got = FEATURES[name].func(x)
        expect = want[name].iloc[day + 1] if day + 1 < len(close) else _next_row(close, volume, name)
        np.testing.assert_allclose(got.to_numpy(), expect.to_numpy(), rtol=1e-6, atol=1e-9, equal_nan=True, err_msg=name)
    assert FEATURES["ret_63d"].func(x).notna().sum() >= 5


def _next_row(close, volume, name):
    """The row after the last day: append an empty row to both tables, and after the prototype's shift(1) this row is
    the value "using data up to the last day"."""
    nxt = close.index[-1] + pd.offsets.BDay(1)
    c = pd.concat([close, pd.DataFrame(np.nan, index=[nxt], columns=close.columns)])
    v = pd.concat([volume, pd.DataFrame(np.nan, index=[nxt], columns=volume.columns)])
    return _prototype(c, v)[name].iloc[-1]


def test_special_cases():
    close, volume = _random()
    x = Inputs(ON, _base(close.columns), None, close.iloc[-253:], volume.iloc[-60:])
    f = {n: FEATURES[n].func(x) for n in NAMES}
    assert pd.isna(f["ma_200"][1]) and pd.notna(f["ma_50"][1]) and pd.isna(f["high_52w"][1])     # only 70 days
    assert pd.isna(f["ma_200"][5]) and pd.notna(f["high_52w"][5])                                # 140 days
    assert f["volume_1d"][3] == 0.0 and pd.isna(f["down_volume_10d"][3])                         # no trades for 10 days: the share cannot be computed
    assert pd.isna(f["range_20d"][4]) and f["vol_20d"][4] == 0.0 and 0 < f["rsi_14"][4] < 100    # price does not move (RSI still keeps the earlier ups and downs)
    assert f["ret_1d"][4] == 0.0
    ok = [0, 6, 7]
    assert ((f["rsi_14"][ok] > 0) & (f["rsi_14"][ok] < 100)).all()
    assert ((f["range_20d"][ok] >= 0) & (f["range_20d"][ok] <= 1)).all() and (f["high_52w"][ok] <= 0).all()
    assert ((f["down_volume_10d"][ok] >= 0) & (f["down_volume_10d"][ok] <= 1)).all()
    short = Inputs(ON, _base(close.columns), None, close.iloc[-3:], volume.iloc[-3:])            # data just started: no error
    for n in NAMES:
        assert len(FEATURES[n].func(short)) == len(close.columns), n
    cap = FEATURES["log_cap"].func(Inputs(ON, pd.DataFrame({"market_cap": [np.e, 0.0, np.nan]}, index=[1, 2, 3])))
    assert cap[1] == pytest.approx(1.0) and cap[[2, 3]].isna().all()


def test_on_fixture_matches_prototype(store):
    """Go through real data access on the fake data (point-in-time, adjustment, turnover): the result of build_features
    matches the prototype computed on the full-history wide tables."""
    portal = DataPortal(store)
    df = build_features(portal, [ON], names=[*NAMES, "log_cap"]).set_index("sid")
    p = portal.at(None)
    days = pd.DatetimeIndex(pd.to_datetime(p.sessions(date(2018, 1, 1), ON)))
    close = p.price_matrix("close", adjust="total").reindex(days)
    split = p.price_matrix("close", adjust="split").reindex(days)
    volume = p.price_matrix("volume", adjust="split").reindex(days)
    want = _prototype(close, split * volume)
    u = df[df["in_universe"]]
    assert len(u) > 20
    for name in NAMES:
        expect = want[name].loc[pd.Timestamp(ON)].reindex(u.index)
        np.testing.assert_allclose(u[name].to_numpy(), expect.to_numpy(), rtol=1e-6, atol=1e-9, equal_nan=True, err_msg=name)
        assert u[name].notna().mean() > 0.8, name
    assert np.allclose(u["log_cap"], np.log(u["market_cap"]))


def test_no_lookahead_and_split(fresh_store):
    """Change prices on the rating date and after: features do not change; there is no fake -75% drop on the split day,
    and turnover does not jump either."""
    from quantlab.data.store import Store
    on = date(2022, 6, 3)                                # SPLIT_4_FOR_1 splits 4-for-1 on 2022-06-01
    before = build_features(DataPortal(fresh_store), [on], names=NAMES)
    row = before.set_index("sid").loc[K.SPLIT_4_FOR_1]
    assert abs(row["ret_3d"]) < 0.3 and abs(row["ma_20"]) < 0.3 and row["volume_1d"] < 4
    px = fresh_store.read("prices_daily", where="date >= ?", params=[on])
    px[["open", "high", "low", "close"]] *= 3.0
    px["volume"] *= 7.0
    txn = fresh_store.begin("test: change prices from the grading day on")
    txn.append("prices_daily", px)
    txn.commit()
    after = build_features(DataPortal(Store(fresh_store.root)), [on], names=NAMES)
    pd.testing.assert_frame_equal(before, after)


def test_inputs_only_load_what_is_needed(portal):
    assert inputs(portal, ON, ["roic"]).dollar_volume is None
    x = inputs(portal, ON, ["volume_1d"])
    assert x.close is None and len(x.dollar_volume) == 60 and x.dollar_volume.index[-1] < pd.Timestamp(ON)
