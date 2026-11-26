"""短期信号的技术因子（quantlab/factors/technical.py）：和研究原型（quantlab/research/tech.py）逐个对答案。"""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantlab.data.portal import DataPortal
from quantlab.factors import technical  # noqa: F401
from quantlab.factors.api import build_features, inputs
from quantlab.factors.registry import FACTORS, Inputs
from quantlab.research import tech as T
from quantlab.testing import cases as K

ON = date(2024, 6, 3)
NAMES = ["ret_1d", "ret_3d", "ret_5d", "ret_10d", "ret_63d", "rsi_14", "rsi_5", "ma_20", "ma_50", "ma_200",
         "high_52w", "range_20d", "vol_20d", "vol_60d", "volume_1d", "volume_5d", "down_volume_10d"]


def _base(sids):
    return pd.DataFrame({"market_cap": 1e9}, index=pd.Index(sids, name="sid"))


def _random(days=400, names=8, seed=0, holes=True):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=days)
    close = pd.DataFrame(50 * np.exp(rng.normal(0, 0.02, (days, names)).cumsum(axis=0)), index=idx)
    volume = pd.DataFrame(rng.uniform(1e6, 5e6, (days, names)), index=idx)
    if holes:
        close.iloc[:330, 1] = np.nan                    # 上市不久：只有 70 天
        close.iloc[380:384, 2] = np.nan                 # 中间停牌 4 天
        volume.iloc[380:384, 2] = np.nan
        volume.iloc[390:, 3] = 0.0                      # 最近 10 天没有成交
        close.iloc[350:, 4] = 7.0                       # 价格一直不动
        close.iloc[:260, 5] = np.nan                    # 140 天：不够 200 日均线，够一年最高价的最少天数
    return close, volume


@pytest.mark.parametrize("day", [399, 395, 388, 383])
def test_matches_research_prototype(day):
    """原型在全部历史上一次算完再取一行；因子只拿最近 253 根算最后一天。两边一个数一个数地对。"""
    close, volume = _random()
    want = T.technical(close, volume)                   # 第 day+1 行用到第 day 行为止的数据
    x = Inputs(ON, _base(close.columns), None, close.iloc[: day + 1].iloc[-253:], volume.iloc[: day + 1].iloc[-60:])
    for name in NAMES:
        got = FACTORS[name].func(x)
        expect = want[name].iloc[day + 1] if day + 1 < len(close) else _next_row(close, volume, name)
        np.testing.assert_allclose(got.to_numpy(), expect.to_numpy(), rtol=1e-6, atol=1e-9, equal_nan=True, err_msg=name)
    assert FACTORS["ret_63d"].func(x).notna().sum() >= 5


def _next_row(close, volume, name):
    """最后一天之后的那一行：给两张表各接一行空的，原型 shift(1) 之后这一行就是"用到最后一天为止"的值。"""
    nxt = close.index[-1] + pd.offsets.BDay(1)
    c = pd.concat([close, pd.DataFrame(np.nan, index=[nxt], columns=close.columns)])
    v = pd.concat([volume, pd.DataFrame(np.nan, index=[nxt], columns=volume.columns)])
    return T.technical(c, v)[name].iloc[-1]


def test_special_cases():
    close, volume = _random()
    x = Inputs(ON, _base(close.columns), None, close.iloc[-253:], volume.iloc[-60:])
    f = {n: FACTORS[n].func(x) for n in NAMES}
    assert pd.isna(f["ma_200"][1]) and pd.notna(f["ma_50"][1]) and pd.isna(f["high_52w"][1])     # 只有 70 天
    assert pd.isna(f["ma_200"][5]) and pd.notna(f["high_52w"][5])                                # 140 天
    assert f["volume_1d"][3] == 0.0 and pd.isna(f["down_volume_10d"][3])                         # 10 天没成交：占比算不出
    assert pd.isna(f["range_20d"][4]) and f["vol_20d"][4] == 0.0 and 0 < f["rsi_14"][4] < 100    # 价格不动（RSI 还留着之前的涨跌）
    assert f["ret_1d"][4] == 0.0
    ok = [0, 6, 7]
    assert ((f["rsi_14"][ok] > 0) & (f["rsi_14"][ok] < 100)).all()
    assert ((f["range_20d"][ok] >= 0) & (f["range_20d"][ok] <= 1)).all() and (f["high_52w"][ok] <= 0).all()
    assert ((f["down_volume_10d"][ok] >= 0) & (f["down_volume_10d"][ok] <= 1)).all()
    short = Inputs(ON, _base(close.columns), None, close.iloc[-3:], volume.iloc[-3:])            # 数据刚开始：不报错
    for n in NAMES:
        assert len(FACTORS[n].func(short)) == len(close.columns), n
    cap = FACTORS["log_cap"].func(Inputs(ON, pd.DataFrame({"market_cap": [np.e, 0.0, np.nan]}, index=[1, 2, 3])))
    assert cap[1] == pytest.approx(1.0) and cap[[2, 3]].isna().all()


def test_on_fixture_matches_prototype(store):
    """假数据上走真的取数（时点、复权、成交额）：build_features 的结果和原型在全历史宽表上算的一致。"""
    portal = DataPortal(store)
    df = build_features(portal, [ON], names=[*NAMES, "log_cap"]).set_index("sid")
    p = portal.at(None)
    days = pd.DatetimeIndex(pd.to_datetime(p.sessions(date(2018, 1, 1), ON)))
    close = p.price_matrix("close", adjust="total").reindex(days)
    split = p.price_matrix("close", adjust="split").reindex(days)
    volume = p.price_matrix("volume", adjust="split").reindex(days)
    want = T.technical(close, split * volume)
    u = df[df["in_universe"]]
    assert len(u) > 20
    for name in NAMES:
        expect = want[name].loc[pd.Timestamp(ON)].reindex(u.index)
        np.testing.assert_allclose(u[name].to_numpy(), expect.to_numpy(), rtol=1e-6, atol=1e-9, equal_nan=True, err_msg=name)
        assert u[name].notna().mean() > 0.8, name
    assert np.allclose(u["log_cap"], np.log(u["market_cap"]))


def test_no_lookahead_and_split(fresh_store):
    """评级日当天和之后的价格改掉，因子不变；拆股当天不会出现 −75% 的假跌幅，成交额也不跳。"""
    from quantlab.data.store import Store
    on = date(2022, 6, 3)                                # SPLIT_4_FOR_1 在 2022-06-01 一拆四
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
