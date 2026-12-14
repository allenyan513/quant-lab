"""history: four ways of calling it; row index and columns; splits are continuous under full adjustment and jump under RAW; empty result; clock set before the split."""
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from quantlab.core.errors import NotSupported
from quantlab.data import calendar as cal
from quantlab.engine.exports import DataNormalizationMode, ResearchBook, Resolution, Symbol
from quantlab.testing import cases as K


@pytest.fixture
def qb(store):
    return ResearchBook(store, as_of=datetime(2024, 6, 3, 9, 0))      # sees data through the 2024-05-31 close


def _check_shape(h):
    assert list(h.columns) == ["open", "high", "low", "close", "volume"]
    assert h.index.names == ["symbol", "time"]
    assert all(isinstance(s, Symbol) for s in h.index.get_level_values("symbol"))
    t = h.index.get_level_values("time")
    assert (t.hour == 16).all() and (t.minute == 0).all()


def test_bars_count(qb):
    spy, c = qb.symbol("SPY"), qb.symbol("C030")
    h = qb.history([spy, c], 60, Resolution.DAILY)
    _check_shape(h)
    assert h.groupby(level="symbol").size().tolist() == [60, 60]
    last = h.loc[spy].index[-1]
    assert last == pd.Timestamp("2024-05-31 16:00")
    one = qb.history(spy, 60)                                       # a single one, frequency defaults to daily
    pd.testing.assert_frame_equal(one, h.loc[[spy]])


def test_range_and_span(qb):
    spy = qb.symbol("SPY")
    r = qb.history([spy], datetime(2024, 1, 1), datetime(2024, 3, 1), Resolution.DAILY)
    _check_shape(r)
    days = r.index.get_level_values("time").normalize()
    assert days[0] == pd.Timestamp("2024-01-02") and days[-1] == pd.Timestamp("2024-02-29")   # 3-01 16:00 > 3-01 00:00
    assert len(r) == len(cal.sessions_between(date(2024, 1, 2), date(2024, 2, 29)))
    s = qb.history([spy], timedelta(days=14), Resolution.DAILY)
    first = s.index.get_level_values("time")[0]
    assert first > pd.Timestamp("2024-06-03 09:00") - pd.Timedelta(days=14)
    assert s.index.get_level_values("time")[-1] == pd.Timestamp("2024-05-31 16:00")
    future = qb.history([spy], datetime(2024, 5, 1), datetime(2025, 1, 1))     # end time is after "now": only up to now
    assert future.index.get_level_values("time")[-1] == pd.Timestamp("2024-05-31 16:00")


def test_split_continuous_by_default_and_jumps_in_raw(store):
    qb = ResearchBook(store, as_of=datetime(2022, 7, 1, 9, 0))
    s = Symbol(K.SPLIT_4_FOR_1, "s")
    adj = qb.history(s, 40)["close"].droplevel(0)
    raw = qb.history(s, 40, data_normalization_mode=DataNormalizationMode.RAW)["close"].droplevel(0)
    split = pd.Timestamp(K.SPLIT_DATE) + pd.Timedelta(hours=16)
    before, after = raw[raw.index < split].iloc[-1], raw[raw.index >= split].iloc[0]
    assert 3.0 < before / after < 5.5                                    # the raw price jumped about 4x on the split day
    a_before, a_after = adj[adj.index < split].iloc[-1], adj[adj.index >= split].iloc[0]
    assert 0.7 < a_before / a_after < 1.4                                # the adjusted price is continuous
    sp = qb.history(s, 40, data_normalization_mode=DataNormalizationMode.SPLIT_ADJUSTED)["close"].droplevel(0)
    assert 0.7 < sp[sp.index < split].iloc[-1] / sp[sp.index >= split].iloc[0] < 1.4


def _ticker(qb, sid):
    return qb.portal.symbols([sid]).iloc[0]


def test_before_split_prices_do_not_change(store):
    """Clock set before the split: the pre-split price (fully adjusted) equals the raw price, unaffected by the later split."""
    qb = ResearchBook(store, as_of=datetime(2022, 5, 27, 9, 0))
    s = qb.symbol(_ticker(qb, K.SPLIT_4_FOR_1))
    adj = qb.history(s, 10, data_normalization_mode=DataNormalizationMode.SPLIT_ADJUSTED)
    raw = qb.history(s, 10, data_normalization_mode=DataNormalizationMode.RAW)
    pd.testing.assert_frame_equal(adj, raw)
    later = ResearchBook(store, as_of=datetime(2022, 7, 1, 9, 0))
    old = later.history(s, datetime(2022, 5, 10), datetime(2022, 5, 26, 16), data_normalization_mode=DataNormalizationMode.RAW)
    first = raw.index.get_level_values("time")[0]
    pd.testing.assert_frame_equal(old.loc[old.index.get_level_values("time") >= first], raw)


def test_last_n_bars_per_security(store):
    """"The latest N bars" means each security's own latest N trading days with trades: a delisted one gives the N before delisting, a newly listed one gives as many as it has."""
    qb = ResearchBook(store, as_of=datetime(2023, 9, 15, 9, 0))
    gone = Symbol(K.DELISTED, "gone")
    h = qb.history(gone, 5)
    assert len(h) == 5 and h.index.get_level_values("time")[-1].date() == K.DELIST_DATE
    ipo = Symbol(K.IPO, "ipo")
    h = qb.history(ipo, 60)
    expect = len(cal.sessions_between(K.IPO_DATE, date(2023, 9, 14)))
    assert len(h) == expect < 60


def test_empty_results(qb):
    assert qb.history(Symbol(None, "NOPE"), 10).empty
    assert qb.history(qb.symbol("SPY"), datetime(2030, 1, 1), datetime(2030, 2, 1)).empty
    e = qb.history([], 10)
    assert e.empty and list(e.columns) == ["open", "high", "low", "close", "volume"]


def test_unsupported_resolution_and_mode(qb):
    with pytest.raises(NotSupported, match="MINUTE"):
        qb.history(qb.symbol("SPY"), 10, Resolution.MINUTE)
    with pytest.raises(NotSupported, match="SCALED_RAW"):
        qb.history(qb.symbol("SPY"), 10, data_normalization_mode=DataNormalizationMode.SCALED_RAW)


def test_volume_adjusted_for_split(store):
    """Under full adjustment volume is adjusted inversely to the split: price x volume is unaffected by the split."""
    qb = ResearchBook(store, as_of=datetime(2022, 7, 1, 9, 0))
    s = Symbol(K.SPLIT_4_FOR_1, "s")
    adj = qb.history(s, 30)
    raw = qb.history(s, 30, data_normalization_mode=DataNormalizationMode.RAW)
    dv_adj = (adj["close"] * adj["volume"]).to_numpy()
    dv_raw = (raw["close"] * raw["volume"]).to_numpy()
    assert dv_adj[-1] == pytest.approx(dv_raw[-1])
