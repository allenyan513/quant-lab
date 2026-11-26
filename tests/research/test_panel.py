"""Panel and answers."""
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
    """SPLIT_4_FOR_1 splits 4-for-1 across 2022-06-01: the answer uses fully adjusted prices, so it is not -75%."""
    row = panel[(panel["sid"] == K.SPLIT_4_FOR_1) & (panel["date"] == pd.Timestamp(2022, 5, 2))].iloc[0]
    raw = DataPortal(store).prices([K.SPLIT_4_FOR_1], ("close",), first=date(2022, 5, 2), last=date(2022, 6, 1),
                                   adjust="raw")["close"]
    assert raw.iloc[-1] / raw.iloc[0] - 1 < -0.6
    assert row["ret_1m"] > -0.5


def test_delisted_uses_last_close(panel, store):
    """DELISTED has no price after 2023-06-30: the answers of earlier rating dates use the last close, no -100%."""
    row = panel[(panel["sid"] == K.DELISTED) & (panel["date"] == pd.Timestamp(2023, 3, 1))].iloc[0]
    p = DataPortal(store)
    want = _ret(p, K.DELISTED, date(2023, 3, 1), K.DELIST_DATE)
    assert row["ret_12m"] == pytest.approx(want)
    assert row["ret_12m"] > -0.99


def test_last_months_have_no_answer(panel):
    last = panel["date"].max()
    assert last == pd.Timestamp(2024, 11, 1)     # data ends 2024-12-31: one month after 12-02 (2025-01-02) has no price, so the whole row is dropped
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
    """Daily grid: h months = 21 x h trading days later. The fake data's daily grid is the last 30 trading days, and
    only the first few days have answers."""
    p = DataPortal(store)
    d = load_panel(store, horizons=(1,), grid="D", first=date(2024, 1, 1))
    assert len(d) and d["date"].max() == pd.Timestamp(p.session_offset(date(2024, 12, 31), -21))
    row = d[d["sid"] == K.DIVIDEND_PAYER].iloc[0]
    later = p.session_offset(row["date"].date(), 21)
    assert row["ret_1m"] == pytest.approx(_ret(p, K.DIVIDEND_PAYER, row["date"].date(), later))


def test_horizon_beyond_exchange_calendar(store):
    """When the month h months later falls outside the NYSE calendar (which only runs about a year ahead) there is no
    error and the answer is unknown.
    This is the situation for the most recent year of rating dates on real data. The fake data ends 2024-12-31, and a
    2024 rating date plus 48 months is 2028."""
    d = load_panel(store, horizons=(48,))
    assert d["date"].max() == pd.Timestamp(2020, 12, 1)         # 48 months after 2020-12 is 2024-12, still within the data
    assert d["beat_48m"].notna().all()
