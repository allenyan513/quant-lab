"""事件研究的工具（quantlab/research/events.py）。"""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantlab.data.portal import DataPortal
from quantlab.research import events as EV
from quantlab.testing import cases as K


def _close(portal, sid, d):
    px = portal.prices([sid], ("close",), first=d, last=d, adjust="total")["close"]
    return float(px.iloc[0])


def test_paths_match_prices(store):
    """第 0 天是事件日；周六的事件顺延到周一。格子 = 那天的收盘 ÷ 第 −1 天的收盘。"""
    p = DataPortal(store)
    ev = pd.DataFrame({"sid": [K.DIVIDEND_PAYER, K.DIVIDEND_PAYER], "date": [date(2021, 3, 1), date(2021, 3, 6)]})
    paths = EV.event_paths(store, ev, before=1, after=5)
    assert list(paths["stock"].columns) == list(range(-1, 6))
    for i, day0 in enumerate([date(2021, 3, 1), date(2021, 3, 8)]):
        base, later = p.session_offset(day0, -1), p.session_offset(day0, 5)
        for name, sid in (("stock", K.DIVIDEND_PAYER), ("spy", K.SPY)):
            assert paths[name].loc[i, -1] == 1.0
            assert paths[name].loc[i, 5] == pytest.approx(_close(p, sid, later) / _close(p, sid, base))
    one = EV.excess(paths, 0, 5)
    want = paths["stock"][5] / paths["stock"][0] - paths["spy"][5] / paths["spy"][0]
    assert one.to_numpy() == pytest.approx(want.to_numpy())
    curve = EV.excess(paths, 0)
    assert list(curve.columns) == list(range(0, 6)) and (curve[0] == 0).all()
    assert curve[5].to_numpy() == pytest.approx(one.to_numpy())


def test_paths_blank_beyond_data(store):
    """事件之后的数据还没到：空，不是 0。"""
    last = DataPortal(store).sessions()[-1]
    paths = EV.event_paths(store, pd.DataFrame({"sid": [K.DIVIDEND_PAYER], "date": [last]}), before=1, after=3)
    assert paths["stock"].loc[0, 0] > 0 and np.isnan(paths["stock"].loc[0, 1])
    assert np.isnan(EV.excess(paths, 0, 3).iloc[0])


def test_groups_use_previous_quarter_only():
    """分界线只来自上一个季度：第一个季度没有组；把本季度的信号全部加大，上一个季度的分界线不变，所以全进最高组。"""
    rng = np.random.default_rng(0)
    dates = pd.Series([date(2020, 2, 3)] * 200 + [date(2020, 5, 4)] * 200)
    signal = pd.Series(rng.normal(size=400))
    g = EV.prior_quantile_groups(dates, signal)
    assert g[:200].isna().all() and set(g[200:]) == {1, 2, 3, 4, 5}
    signal[200:] += 100
    assert (EV.prior_quantile_groups(dates, signal)[200:] == 5).all()


def test_by_quarter():
    dates = pd.Series([date(2020, 2, 3)] * 2 + [date(2020, 5, 4)] * 2)
    t = EV.by_quarter(pd.Series([0.1, -0.3, 0.2, 0.4]), pd.Series([1, 1, 5, 5]), dates)
    assert t.loc["2020Q1", 1] == pytest.approx(-0.1) and t.loc["2020Q2", 5] == pytest.approx(0.3)
    b = EV.by_quarter(pd.Series([0.1, -0.3, 0.2, 0.4]), pd.Series([1, 1, 5, 5]), dates, beat=True)
    assert b.loc["2020Q1", 1] == 0.5 and b.loc["2020Q2", 5] == 1.0
