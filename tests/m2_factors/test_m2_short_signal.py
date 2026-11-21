"""短期交易信号的研究流程（quantlab/research/short_signal.py）和随机基准（daily.random_baseline）。"""
import numpy as np
import pandas as pd
import pytest

from quantlab.research import daily as DY
from quantlab.research import short_signal as SS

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
    """把 2021 年及以后的答案全改掉，再加上年底最后 horizon 天的（它们的答案要到 2021 年才揭晓）：2021 年的分数一个都不变。"""
    d, days = _frame()
    a = SS.walk_forward(d, ["x"], days, horizon=7, trees=SMALL, rounds=20, first_test=2020)
    assert a[d["date"].dt.year == 2019].isna().all() and a[d["date"].dt.year >= 2020].notna().all()
    first_2021 = int(np.searchsorted(days, np.datetime64("2021-01-01")))
    changed = d.copy()
    changed.loc[changed["dn"] >= first_2021 - 7, "y"] = 0.0
    b = SS.walk_forward(changed, ["x"], days, horizon=7, trees=SMALL, rounds=20, first_test=2020)
    y2021 = d["date"].dt.year == 2021
    assert np.allclose(a[y2021], b[y2021])
    assert np.corrcoef(a[y2021], d.loc[y2021, "x"])[0, 1] > 0.9          # 学到了 x 越大越好
    other = SS.walk_forward(d, ["x"], days, horizon=7, phase=1, trees=SMALL, rounds=20, first_test=2020)
    assert not np.allclose(a[y2021], other[y2021])                         # 换一批训练日子，模型不同


def test_random_baseline_is_centred_on_zero():
    rng = np.random.default_rng(1)
    idx = pd.bdate_range("2020-06-01", periods=260)
    px = pd.DataFrame(100 * np.exp(rng.normal(0, 0.02, (260, 80)).cumsum(axis=0)), index=idx)
    universe = pd.DataFrame(True, index=idx, columns=px.columns)
    r = DY.random_baseline(universe, px, None, 3, draws=60, min_names=20)
    assert len(r) == 60 and {"main", "main_t", "ex_S", "ex_D", "S-D", "过线"} <= set(r.columns)
    assert abs(r["main"].mean()) < 0.5 and abs(r["ex_S"].mean()) < 0.1 and r["main"].std() > 0
    again = DY.random_baseline(universe, px, None, 3, draws=60, min_names=20)
    pd.testing.assert_frame_equal(r, again)                                # 同一个种子，同样的结果


def test_build_dataset_on_fixture(store):
    """假数据上能搭出数据集：特征只来自 tech 和月度因子表，y 是当天的排名。没有因子表的假数据就跳过。"""
    if not store.has("features"):
        pytest.skip("假数据里没有 features 表")
    data = SS.build_dataset(store, first="2020-06-01", history_from="2019-01-01")
    d = data.d
    assert len(d) and set(data.features) & {"rsi_14", "volume_5d", "ey_own_pct", "roic"} == {"rsi_14", "volume_5d", "ey_own_pct", "roic"}
    assert not set(data.market) & set(data.features) and set(data.market) <= set(d.columns)
    assert d["y"].between(0, 1).all() and d.groupby("date")["y"].max().eq(1.0).all()
    wide = SS.to_wide(data, d["y"])
    row = d.iloc[len(d) // 2]
    assert wide.loc[row["date"], row["sid"]] == pytest.approx(row["y"])
