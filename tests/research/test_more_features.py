"""Five more features: gross_profitability, sue (fundamental), momentum_12_1, reversal_1m, low_volatility (price)."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantlab.features.api import build_features, inputs
from quantlab.features.registry import FEATURES, Inputs
from quantlab.testing import cases as K

ON = date(2024, 11, 15)


def _base(sids):
    return pd.DataFrame({"market_cap": 1.0}, index=pd.Index(sids, name="sid"))


def test_gross_profitability_hand_example():
    ends = pd.to_datetime(["2024-09-30", "2024-06-30", "2024-03-31", "2023-12-31"])
    q = pd.DataFrame({"sid": [1] * 4 + [2] * 4, "period_end": list(ends) * 2, "q": list(range(4)) * 2,
                      "gross_profit": [10.0, 20.0, 30.0, 40.0] * 2,
                      "total_assets": [500.0, 1.0, 1.0, 1.0, -5.0, 1.0, 1.0, 1.0]})
    s = FEATURES["gross_profitability"].func(Inputs(ON, _base([1, 2]), q))
    assert s[1] == pytest.approx(100 / 500)                      # only the latest period's total assets are used
    assert pd.isna(s[2])                                         # total assets <= 0


def test_sue_hand_example():
    ends = pd.date_range(end="2024-09-30", periods=12, freq="QE")[::-1]
    ni1 = [20.0, 12, 11, 10, 10, 10, 10, 10, 10, 10, 10, 10]     # only the latest period is 10 higher than a year ago, the other year-over-year changes are 0, 2, 1, 0...
    ni2 = [5.0, 5, 5, 5, 5, 5, np.nan, np.nan, np.nan, np.nan, np.nan, np.nan]   # year-over-year change has only 2 periods
    q = pd.DataFrame({"sid": [1] * 12 + [2] * 12, "period_end": list(ends) * 2, "q": list(range(12)) * 2,
                      "net_income": ni1 + ni2})
    s = FEATURES["sue"].func(Inputs(ON, _base([1, 2]), q))
    change = np.array([20 - 10, 12 - 10, 11 - 10, 10 - 10, 0, 0, 0, 0], dtype=float)
    assert s[1] == pytest.approx(10 / change.std(ddof=1))
    assert pd.isna(s[2])


def _closes(n, growth):
    """n daily bars, every security rises by a fixed `growth` each day (rows are dates, columns are sid)."""
    days = pd.bdate_range("2023-01-02", periods=n)
    return pd.DataFrame({sid: (1 + g) ** np.arange(n) for sid, g in growth.items()}, index=days)


def test_price_features_hand_example():
    c = _closes(253, {1: 0.001, 2: -0.002})
    x = Inputs(ON, _base([1, 2, 3]), None, c)
    mom = FEATURES["momentum_12_1"].func(x)
    assert mom[1] == pytest.approx(1.001 ** 231 - 1)             # from 252 days ago to 21 days ago: 231 days
    assert mom[2] == pytest.approx(0.998 ** 231 - 1)
    assert pd.isna(mom[3])                                       # no price
    rev = FEATURES["reversal_1m"].func(x)
    assert rev[1] == pytest.approx(-(1.001 ** 21 - 1))
    vol = FEATURES["low_volatility"].func(x)
    assert vol[1] == pytest.approx(0.0, abs=1e-9)                # rises the same every day: volatility 0
    noisy = c.copy()
    noisy[1] = noisy[1] * np.where(np.arange(253) % 2 == 0, 1.01, 1.0)
    assert FEATURES["low_volatility"].func(Inputs(ON, _base([1]), None, noisy))[1] < -0.1


def test_price_features_need_enough_history():
    x = Inputs(ON, _base([1]), None, _closes(100, {1: 0.001}))
    assert pd.isna(FEATURES["momentum_12_1"].func(x)[1])
    assert pd.notna(FEATURES["reversal_1m"].func(x)[1])
    assert pd.isna(FEATURES["low_volatility"].func(x)[1])         # 99 daily returns < 120


def test_momentum_is_continuous_across_split(portal):
    """SPLIT_4_FOR_1 splits 4-for-1 on 2022-06-01: with fully adjusted prices, momentum does not show -75% because of
    the split."""
    on = date(2022, 9, 1)
    x = inputs(portal, on, ["momentum_12_1", "reversal_1m"])
    assert x.close.index.min() < pd.Timestamp(2022, 6, 1) < x.close.index.max()
    mom = FEATURES["momentum_12_1"].func(x)[K.SPLIT_4_FOR_1]
    raw = portal.at(on).prices([K.SPLIT_4_FOR_1], ("close",), bars=253, adjust="raw")["close"]
    raw_mom = raw.iloc[-22] / raw.iloc[0] - 1
    assert mom == pytest.approx((1 + raw_mom) * 4 - 1)          # the price before the split is continuous only after dividing by 4; this one pays no dividends


def test_build_with_all_features(monthly):
    u = monthly[monthly["in_universe"] & (monthly["date"] >= pd.Timestamp(2021, 1, 1))]
    for n in ("gross_profitability", "sue", "momentum_12_1", "reversal_1m", "low_volatility"):
        assert u[n].notna().mean() > 0.9, n
    assert u.loc[u["sid"] == K.NO_STATEMENTS, ["gross_profitability", "sue"]].isna().all().all()
    assert u.loc[u["sid"] == K.NO_STATEMENTS, "momentum_12_1"].notna().all()       # price features need no statements


def test_ipo_has_no_momentum_until_a_year(portal):
    df = build_features(portal, [date(2024, 3, 1), date(2024, 10, 1)], names=["momentum_12_1"])
    ipo = df[df["sid"] == K.IPO].set_index("date")["momentum_12_1"]
    assert pd.isna(ipo[pd.Timestamp(2024, 3, 1)]) and pd.notna(ipo[pd.Timestamp(2024, 10, 1)])


def test_rows_on_non_session_days_are_ignored(fresh_store):
    """Non-trading-day rows mixed into the daily bars (crypto weekend quotes have appeared in real data): price features
    count only trading days, the result is unchanged."""
    from quantlab.data.portal import DataPortal
    on = date(2024, 6, 3)
    names = ["momentum_12_1", "reversal_1m", "low_volatility"]
    before = build_features(DataPortal(fresh_store), [on], names=names)
    weekend = pd.DataFrame({"sid": K.SPY, "date": pd.to_datetime(["2024-01-06", "2024-03-09", "2024-05-25"]),
                            "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0})
    weekend["known_date"] = weekend["date"]
    txn = fresh_store.begin("test: rows on market holidays")
    txn.append("prices_daily", weekend)
    txn.commit()
    from quantlab.data.store import Store
    after = build_features(DataPortal(Store(fresh_store.root)), [on], names=names)
    pd.testing.assert_frame_equal(before, after)
