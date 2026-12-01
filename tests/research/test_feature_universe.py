"""The stock pool us_top3000_adv1m: the cases deliberately arranged in the fake data (quantlab/testing/cases.py) each
land where they should."""
from datetime import date

import pandas as pd

from quantlab.features import universe as U
from quantlab.testing import cases as K


def test_columns_and_types(portal):
    x = U.universe(portal, date(2024, 6, 3))
    assert list(x.columns) == U.COLUMNS
    assert x.index.name == "sid" and x.index.dtype == "int32" and x.index.is_monotonic_increasing
    assert x["universe_rank"].dtype == "Int32" and x["in_universe"].dtype == bool
    assert x["in_universe"].sum() > 40


def test_only_common_non_adr(portal):
    x = U.universe(portal, date(2024, 6, 3))
    for sid in (K.SPY, K.RSP, K.IWM, K.QQQ, K.ADR):
        assert sid not in x.index


def test_one_share_class_per_company(portal):
    x = U.universe(portal, date(2024, 6, 3))
    assert K.CLASS_B in x.index and K.CLASS_A not in x.index
    assert x.at[K.CLASS_B, "symbol"] == "XYZ.B"                 # the external spelling
    assert not x["company_id"].duplicated().any()


def test_below_one_dollar_has_no_rank(portal):
    """Price below $1: there is a candidate row, but no rank and not in the pool. REVERSE_SPLIT is below $1 before the
    reverse split, and enough after it (price times 10)."""
    for sid, on in ((K.PENNY, date(2024, 6, 3)), (K.REVERSE_SPLIT, date(2021, 2, 1))):
        x = U.universe(portal, on)
        assert x.at[sid, "price"] < 1
        assert pd.isna(x.at[sid, "universe_rank"]) and not x.at[sid, "in_universe"]
    after = U.universe(portal, date(2021, 4, 1))
    assert after.at[K.REVERSE_SPLIT, "price"] >= 1 and pd.notna(after.at[K.REVERSE_SPLIT, "universe_rank"])


def test_illiquid_ranked_but_out(portal):
    x = U.universe(portal, date(2024, 6, 3))
    assert pd.notna(x.at[K.ILLIQUID, "universe_rank"])
    assert x.at[K.ILLIQUID, "adv_60d"] < U.MIN_DOLLAR_VOLUME
    assert not x.at[K.ILLIQUID, "in_universe"]


def test_delisted_only_before(portal):
    assert K.DELISTED in U.universe(portal, date(2023, 6, 1)).index
    assert K.DELISTED not in U.universe(portal, date(2023, 8, 1)).index


def test_ipo_needs_20_traded_days(portal):
    early = U.universe(portal, date(2023, 9, 15))                # listed 9 trading days ago
    assert K.IPO in early.index
    assert pd.isna(early.at[K.IPO, "adv_60d"]) and not early.at[K.IPO, "in_universe"]
    later = U.universe(portal, date(2023, 11, 1))                # 40-odd trading days
    assert pd.notna(later.at[K.IPO, "adv_60d"])


def test_symbol_as_of_the_day(portal):
    assert U.universe(portal, date(2021, 5, 3)).at[K.RENAMED, "symbol"] == K.OLD_SYMBOL
    assert U.universe(portal, date(2021, 7, 1)).at[K.RENAMED, "symbol"] == "NEWN"


def test_price_and_cap_are_previous_close(portal):
    on = date(2024, 6, 3)
    x = U.universe(portal, on)
    prev = portal.at(on).visible_through
    assert prev == date(2024, 5, 31)
    raw = portal.prices([K.SPLIT_4_FOR_1], ("close",), first=prev, last=prev, adjust="raw")
    assert x.at[K.SPLIT_4_FOR_1, "price"] == raw["close"].iloc[0]


def test_rank_is_by_market_cap(portal):
    x = U.universe(portal, date(2024, 6, 3))
    r = x.dropna(subset=["universe_rank"]).sort_values("universe_rank")
    assert r["market_cap"].is_monotonic_decreasing
    assert list(r["universe_rank"]) == list(range(1, len(r) + 1))


def test_top_n_cut(portal, monkeypatch):
    monkeypatch.setattr(U, "TOP_N", 10)
    x = U.universe(portal, date(2024, 6, 3))
    assert x["in_universe"].sum() <= 10
    assert (x.loc[x["in_universe"], "universe_rank"] <= 10).all()


def test_future_day_uses_last_data_day(portal):
    x = U.universe(portal, date(2025, 1, 2))                     # the next trading day after the last day of data
    assert x["in_universe"].sum() > 40
