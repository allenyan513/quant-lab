"""Treasury yields (treasury_daily, quantlab/data/ingest/treasury.py): parsing, FMP's 90-day windows, the first load, the
daily update, and a store that had no rows before (2026-12-18). Fake FMP only (tests/data/fake_fmp.py)."""
from datetime import date, datetime, time

import pandas as pd
import pytest
from fake_fmp import FakeFmp
from test_pipeline import evening, loaded

from quantlab.data.portal import DataPortal
from quantlab.data.providers.fmp import parse
from quantlab.data.store import Store
from quantlab.data.update import update
from quantlab.testing import cases as K


def ts(d):
    return pd.Timestamp(d)


def test_rows_are_fractions_of_trading_days():
    got = parse.treasury_rows([
        {"date": "2026-11-14", "month1": 3.7, "year10": 4.6},                 # a Saturday: dropped
        {"date": "2026-11-13", "month1": 3.73, "month3": 3.83, "year30": 5.2},
        {"date": "2026-11-12"},                                             # no yields at all: dropped
        {"date": None, "month1": 3.0},
    ])
    assert got["date"].tolist() == [ts("2026-11-13")]
    row = got.iloc[0]
    assert row["month1"] == pytest.approx(0.0373) and row["month3"] == pytest.approx(0.0383) and row["year30"] == pytest.approx(0.052)
    assert pd.isna(row["month2"]) and row["known_date"] == row["date"]
    assert list(got.columns) == parse.TREASURY_COLUMNS
    assert parse.treasury_rows([]).empty


def test_a_long_range_is_fetched_in_windows_of_at_most_90_days(store):
    """Two years: every call asks for 90 days or fewer (the fake FMP refuses more, as FMP does) and the rows are the world's."""
    fake = FakeFmp(store, date(2024, 12, 31))
    rows, failed = fake.provider().treasury(date(2023, 1, 3), date(2024, 12, 31))
    calls = [q for e, q in fake.calls if e == "treasury-rates"]
    assert failed == [] and len(calls) >= 9
    assert all((ts(q["to"]) - ts(q["from"])).days <= 90 for q in calls)
    world = store.read("treasury_daily").set_index("date")
    world = world[(world.index >= ts("2023-01-03")) & (world.index <= ts("2024-12-31"))]
    assert rows["date"].tolist() == world.index.tolist()
    assert rows.set_index("date")["month1"].to_numpy() == pytest.approx(world["month1"].to_numpy())


def test_a_window_that_fails_is_reported(store):
    fake = FakeFmp(store, date(2024, 12, 31))
    fake.spoil["treasury-rates"] = lambda q, out: __import__("httpx").Response(500) if q["from"] < "2024-03-01" else out
    rows, failed = fake.provider().treasury(date(2024, 1, 2), date(2024, 6, 28))
    assert failed and all(w < "2024-03-01" for w in failed) and len(rows) and rows["date"].min() >= ts("2024-03-01")


@pytest.mark.slow
def test_load_then_update_fill_the_yields(store, tmp_path, settings):
    """The first load brings the yields of its range; the next update adds the new day."""
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), first=date(2022, 1, 3))
    t = got.read("treasury_daily")
    assert t["date"].min() == ts("2022-01-03") and t["date"].max() == ts("2022-12-30")
    assert t.set_index("date").loc[ts("2022-06-16"), "month1"] == pytest.approx(K.TREASURY_MONTH1[date(2022, 6, 16)])
    day = date(2023, 1, 3)
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version).read("treasury_daily")
    assert new["date"].max() == ts(day) and new["date"].min() == ts("2022-01-03")
    assert fake.unarchived(got.root) == []                   # every response is archived (#369)


@pytest.mark.slow
def test_a_store_with_no_yields_fetches_them_from_its_first_day(store, tmp_path, settings):
    """Data pulled before the table existed: the first update after the upgrade fetches the whole history, from the store's
    first trading day; the update after that refetches only the last few days."""
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), first=date(2022, 1, 3))
    txn = got.begin("as before 2026-12-18")
    txn.write("treasury_daily", got.read("treasury_daily").iloc[0:0], replace_table=True)
    got = Store(got.root, txn.commit())
    day = date(2023, 1, 3)
    fake.today, fake.calls = day, []
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    t = Store(got.root, report.version).read("treasury_daily")
    assert t["date"].min() == ts("2022-01-03") and t["date"].max() == ts(day)
    full = [q for e, q in fake.calls if e == "treasury-rates"]
    assert len(full) >= 4
    day2 = date(2023, 1, 4)
    fake.today, fake.calls = day2, []
    update(Store(got.root, report.version), day2, settings, source=fake.provider(), now=evening(day2), log=lambda m: None)
    assert len([q for e, q in fake.calls if e == "treasury-rates"]) == 1


def test_the_yield_reader_waits_for_known_date(fresh_store):
    """DataPortal.treasury_yield (the broker's benchmark for interest on cash) cuts by known_date, not by date: a row dated
    03-01 but known only on 03-05 is not seen on 03-04, by an .at() portal or by the base portal asked with on=."""
    txn = fresh_store.begin("a late yield")
    rows = pd.DataFrame({m: [float("nan")] * 2 for m in parse.MATURITIES})
    rows = rows.assign(date=pd.to_datetime(["2024-02-01", "2024-03-01"]), month1=[0.04, 0.05],
                       known_date=pd.to_datetime(["2024-02-01", "2024-03-05"]))
    txn.write("treasury_daily", rows, replace_table=True)
    base = DataPortal(Store(fresh_store.root, txn.commit()))
    at = lambda d: base.at(datetime.combine(d, time(16))).treasury_yield()   # noqa: E731
    assert at(date(2024, 3, 4)) == 0.04 and at(date(2024, 3, 5)) == 0.05
    assert base.treasury_yield(on=date(2024, 3, 4)) == 0.04 and base.treasury_yield(on=date(2024, 3, 5)) == 0.05
    assert base.treasury_yield(on=date(2024, 1, 31)) is None and base.treasury_yield("year30", on=date(2024, 3, 5)) is None
