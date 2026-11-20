"""面板和答案（M2 文档 6.1 节）。"""
from datetime import date

import pandas as pd
import pytest

from quantlab.data.portal import DataPortal
from quantlab.research.panel import load_panel
from quantlab.testing import cases as K


@pytest.fixture(scope="module")
def panel(store):
    return load_panel(store, horizons=(1, 12))


def _ret(portal, sid, a, b):
    px = portal.prices([sid], ("close",), first=a, last=b, adjust="total")["close"].droplevel("sid")
    return px.loc[pd.Timestamp(b)] / px.loc[pd.Timestamp(a)] - 1


def test_answer_matches_prices(panel, store):
    p = DataPortal(store)
    row = panel[(panel["sid"] == K.DIVIDEND_PAYER) & (panel["date"] == pd.Timestamp(2021, 3, 1))].iloc[0]
    assert row["ret_12m"] == pytest.approx(_ret(p, K.DIVIDEND_PAYER, date(2021, 3, 1), date(2022, 3, 1)))
    assert row["spy_12m"] == pytest.approx(_ret(p, K.SPY, date(2021, 3, 1), date(2022, 3, 1)))
    assert row["excess_12m"] == pytest.approx(row["ret_12m"] - row["spy_12m"])
    assert row["beat_12m"] == float(row["excess_12m"] > 0)
    assert row["ret_1m"] == pytest.approx(_ret(p, K.DIVIDEND_PAYER, date(2021, 3, 1), date(2021, 4, 1)))
    assert row["period"] == "2021+"
    old = panel[panel["date"] < pd.Timestamp(2021, 1, 1)]
    assert (old["period"] == "2008-2020").all()


def test_split_is_continuous(panel, store):
    """SPLIT_4_FOR_1 跨过 2022-06-01 的一拆四：答案用全复权价，不会是 −75%。"""
    row = panel[(panel["sid"] == K.SPLIT_4_FOR_1) & (panel["date"] == pd.Timestamp(2022, 5, 2))].iloc[0]
    raw = DataPortal(store).prices([K.SPLIT_4_FOR_1], ("close",), first=date(2022, 5, 2), last=date(2022, 6, 1),
                                   adjust="raw")["close"]
    assert raw.iloc[-1] / raw.iloc[0] - 1 < -0.6
    assert row["ret_1m"] > -0.5


def test_delisted_uses_last_close(panel, store):
    """DELISTED 2023-06-30 之后没有价格：之前的评级日的答案按最后一个收盘价算，不记 −100%。"""
    row = panel[(panel["sid"] == K.DELISTED) & (panel["date"] == pd.Timestamp(2023, 3, 1))].iloc[0]
    p = DataPortal(store)
    want = _ret(p, K.DELISTED, date(2023, 3, 1), K.DELIST_DATE)
    assert row["ret_12m"] == pytest.approx(want)
    assert row["ret_12m"] > -0.99


def test_last_months_have_no_answer(panel):
    last = panel["date"].max()
    assert last == pd.Timestamp(2024, 11, 1)     # 数据到 2024-12-31：12-02 的一个月后（2025-01-02）没有价格，整行不留
    assert panel.loc[panel["date"] == last, "ret_12m"].isna().all()
    assert panel.loc[panel["date"] == last, "ret_1m"].notna().all()
    with_12 = panel.dropna(subset=["ret_12m"])
    assert with_12["date"].max() == pd.Timestamp(2023, 12, 1)


def test_only_universe_and_columns(panel, store):
    assert set(panel["sid"]).isdisjoint({K.ILLIQUID, K.PENNY, K.ADR, K.SPY})
    small = load_panel(store, columns=["roic"])
    assert {"roic", "symbol", "adv_60d", "beat_12m", "period"} <= set(small.columns)
    assert "earnings_yield" not in small.columns


def test_monthly_cap():
    from quantlab.research import panel as P
    assert P.MONTHLY_CAP == 10.0


def test_daily_grid(store):
    """每天的网格：h 个月 = 21 × h 个交易日之后。假数据的每日网格是最后 30 个交易日，只有前面几天有答案。"""
    p = DataPortal(store)
    d = load_panel(store, horizons=(1,), grid="D", first=date(2024, 1, 1))
    assert len(d) and d["date"].max() == pd.Timestamp(p.session_offset(date(2024, 12, 31), -21))
    row = d[d["sid"] == K.DIVIDEND_PAYER].iloc[0]
    later = p.session_offset(row["date"].date(), 21)
    assert row["ret_1m"] == pytest.approx(_ret(p, K.DIVIDEND_PAYER, row["date"].date(), later))


def test_horizon_beyond_exchange_calendar(store):
    """h 个月后的那个月超出纽交所日历的范围（它只往后排一年左右）时不报错，答案未知。
    真实数据上最近一年的评级日就是这种情况（I2 时发现）。假数据到 2024-12-31，2024 年的评级日 48 个月后是 2028 年。"""
    d = load_panel(store, horizons=(48,))
    assert d["date"].max() == pd.Timestamp(2020, 12, 1)         # 2020-12 的 48 个月后是 2024-12，还在数据里
    assert d["beat_48m"].notna().all()
