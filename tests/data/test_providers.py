"""The provider contract: what every data source must answer, checked on the fake data.

A new source adds a factory to SOURCES (a provider serving the fake world as of `today`) and passes every test here.
The fake world (quantlab/testing/fixtures.py) has a split, a delisting, a renamed code, statements in CAD; cases names them.
"""
from datetime import date

import pandas as pd
import pytest
from fake_fmp import FakeFmp

from quantlab.data.providers.base import COLUMNS, OPTIONAL, REQUIRED, Provider
from quantlab.data.providers.memory import MemoryProvider
from quantlab.testing import cases as K

TODAY = date(2024, 6, 3)
SOURCES = {
    "memory": lambda world, today: MemoryProvider(world, today),
    "fmp": lambda world, today: FakeFmp(world, today).provider(),      # the real FMP adapter over a fake FMP
}


@pytest.fixture(params=sorted(SOURCES))
def source(request, store) -> Provider:
    p = SOURCES[request.param](store, TODAY)
    yield p
    p.close()


def _code(store, sid: int) -> str:
    y = store.read("symbols").sort_values("start_date")
    return str(y.loc[y["sid"] == sid, "symbol_fmp"].iloc[-1])


@pytest.fixture
def asked(store) -> dict[str, int]:
    """Codes to ask for, with sids of our own (not the world's), so a provider must put the given ones on its rows."""
    sids = [K.SPY, K.SPLIT_4_FOR_1, K.DIVIDEND_PAYER, K.FOREIGN, K.FIRST_ORDINARY]
    return {_code(store, s): 1000 + s for s in sids}


def _shape(rows: pd.DataFrame, dataset: str, asked: dict[str, int] | None = None) -> None:
    assert list(rows.columns) == COLUMNS[dataset], dataset
    if "known_date" in rows and len(rows):
        assert (pd.to_datetime(rows["known_date"]) <= pd.Timestamp(TODAY)).all(), f"{dataset}: rows from the future"
    if asked is not None and len(rows):
        assert set(rows["sid"]) <= set(asked.values()), f"{dataset}: sids that were not asked for"


def test_offers_every_required_dataset_and_only_known_ones(source):
    assert REQUIRED <= source.datasets <= set(COLUMNS)


def test_listing_is_todays_stocks(source, store):
    got = source.listing()
    _shape(got, "listing")
    assert _code(store, K.FIRST_ORDINARY) in set(got["symbol"])
    assert not got["is_etf"].any()
    assert _code(store, K.DELISTED) not in set(got["symbol"])           # delisted 2023-06-30, before today


def test_profiles_answer_the_codes_asked_for(source, asked):
    got = source.profiles([*asked, "NOSUCH"])
    _shape(got, "profiles")
    assert set(got["symbol"]) == set(asked)
    assert bool(got.loc[got["symbol"] == "SPY", "is_etf"].iloc[0])


def test_prices_are_raw_trading_day_bars_with_the_given_sids(source, asked):
    rows, _ = source.prices({**asked, "NOSUCH": 9999}, date(2022, 5, 1), date(2022, 7, 1))
    _shape(rows, "prices", {**asked, "NOSUCH": 9999})
    assert set(rows["sid"]) == set(asked.values())
    assert rows["date"].between(pd.Timestamp(2022, 5, 1), pd.Timestamp(2022, 7, 1)).all()
    assert (rows["close"] > 0).all()
    assert not rows.duplicated(["sid", "date"]).any()
    split = rows[rows["sid"] == 1000 + K.SPLIT_4_FOR_1].set_index("date")["close"]
    before, after = split[split.index < pd.Timestamp(K.SPLIT_DATE)].iloc[-1], split[pd.Timestamp(K.SPLIT_DATE)]
    assert 3 < before / after < 5, "prices must be raw: the 4-for-1 split shows as a drop"


def test_prices_stop_at_today(source, asked):
    rows, _ = source.prices(asked, date(2024, 5, 1), date(2024, 12, 31))
    assert rows["date"].max() <= pd.Timestamp(TODAY)


def test_actions_give_the_split_ratio_and_dividends(source, asked):
    splits, dividends = source.actions(asked, date(2019, 1, 1), TODAY)
    _shape(splits, "splits", asked)
    _shape(dividends, "dividends", asked)
    mine = splits[splits["sid"] == 1000 + K.SPLIT_4_FOR_1]
    assert list(mine["ratio"]) == [4.0] and mine["date"].iloc[0] == pd.Timestamp(K.SPLIT_DATE)
    assert (dividends.loc[dividends["sid"] == 1000 + K.DIVIDEND_PAYER, "amount"] > 0).any()


def test_statements_are_version_one_known_after_the_period(source, asked):
    for freq in ("Q", "A"):
        rows, failed = source.statements(asked, freq, 8)
        _shape(rows, "statements", asked)
        assert not failed
        assert (rows["freq"] == freq).all() and (rows["version"] == 1).all()
        assert (rows["known_date"] > rows["period_end"]).all()
        assert rows.groupby("sid").size().max() <= 8
    q, _ = source.statements(asked, "Q", 8)
    assert set(q.loc[q["sid"] == 1000 + K.FOREIGN, "currency"]) == {"CAD"}


def test_optional_datasets_have_the_shape_or_are_empty(source, asked):
    first, last = date(2023, 1, 1), TODAY
    answers = {
        "symbol_changes": source.symbol_changes(),
        "delisted": source.delisted(),
        "adjusted": source.adjusted(asked, first, last),
        "market_caps": source.market_caps(asked, first, last),
        "earnings": source.earnings(asked)[0],
        "ratings": source.ratings(asked)[0],
        "estimates": source.estimates(asked, TODAY)[0],
        "fx": source.fx(["CAD", "EUR"], first, last)[0],
        "treasury": source.treasury(first, last)[0],
    }
    assert set(answers) == OPTIONAL
    for dataset, rows in answers.items():
        assert list(rows.columns) == COLUMNS[dataset], dataset
        if dataset not in source.datasets:
            assert rows.empty, f"{dataset} is not offered, so it must answer empty"
        if "sid" in rows and len(rows):
            assert set(rows["sid"]) <= set(asked.values()), dataset
        if "known_date" in rows and len(rows):
            assert (pd.to_datetime(rows["known_date"]) <= pd.Timestamp(TODAY)).all(), dataset


def test_the_daily_update_ranges_agree_with_the_history(source, asked):
    first = date(2024, 1, 1)
    if "earnings" in source.datasets:
        recent = source.earnings_between(asked, first, TODAY)
        assert list(recent.columns) == COLUMNS["earnings"]
        assert recent["announce_date"].between(pd.Timestamp(first), pd.Timestamp(TODAY)).all()
    if "ratings" in source.datasets:
        recent = source.ratings_since(asked, first)
        assert (recent["date"] >= pd.Timestamp(first)).all()


def test_a_dataset_left_out_answers_empty(store, asked):
    p = MemoryProvider(store, TODAY, leave_out={"market_caps", "ratings", "estimates"})
    assert "market_caps" not in p.datasets
    assert p.market_caps(asked, date(2023, 1, 1), TODAY).empty
    assert p.ratings(asked)[0].empty and p.ratings_since(asked, date(2024, 1, 1)).empty
    assert not p.prices(asked, date(2024, 1, 1), TODAY)[0].empty
    with pytest.raises(ValueError):
        MemoryProvider(store, TODAY, leave_out={"prices"})


# -- A source without the optional datasets --

MINIMAL = frozenset({"market_caps", "earnings", "ratings", "estimates", "fx", "delisted", "symbol_changes"})


def test_a_source_without_the_optional_datasets_still_loads_and_updates(store, settings):
    """Only the required datasets: the loaders skip the rest, market caps come from the statements' shares x the close,
    and the checks that watch a missing dataset say they were skipped."""
    from test_pipeline import evening

    from quantlab.data.load import load
    from quantlab.data.store import Store
    from quantlab.data.update import update
    root, last = settings.data_root, date(2023, 12, 29)
    load(root, settings, date(2023, 1, 3), last, source=MemoryProvider(store, last, MINIMAL), log=lambda m: None)
    got = Store(root)
    assert not got.has("ratings") and not got.has("fx_daily")
    caps = got.read("market_cap", where="date = ?", params=[last])
    st = got.read("statements", ["sid", "shares_diluted"])
    assert set(caps["sid"]) == set(st.loc[st["shares_diluted"] > 0, "sid"]) - {K.DELISTED}        # every company that files
    px = got.read("prices_daily", ["sid", "date", "close"], "date = ?", [last]).set_index("sid")["close"]
    one = caps.set_index("sid").loc[K.FIRST_ORDINARY]
    assert one["market_cap"] == pytest.approx(one["shares"] * px[K.FIRST_ORDINARY])

    day = date(2024, 1, 2)
    report = update(got, day, settings, source=MemoryProvider(store, day, MINIMAL), now=evening(day), log=lambda m: None)
    checks = {c.name: c for c in report.checks}
    assert checks["caps.coverage"].ok and checks["caps.coverage"].detail == "Skipped: the data source doesn't provide market_caps"
    assert checks["fx.coverage"].detail == "Skipped: the data source doesn't provide fx"
    new = Store(root, report.version)
    assert len(new.read("market_cap", where="date = ?", params=[day])) == len(caps)


def test_the_source_is_remembered_beside_the_data(settings):
    from quantlab.core.errors import QuantLabError
    from quantlab.data import providers
    assert providers.recorded(settings) is None
    providers.record(settings, "fmp")
    assert providers.recorded(settings) == "fmp"
    with pytest.raises(QuantLabError, match="No FMP key"):                     # the recorded one is what connect opens
        providers.connect(settings)
    with pytest.raises(QuantLabError, match="Unknown data source"):
        providers.connect(settings, "nosuch")
