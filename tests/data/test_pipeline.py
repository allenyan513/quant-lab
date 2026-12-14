"""End to end: fake FMP -> load / daily update -> data warehouse. Compared item by item with the "world" that the fake FMP was built from."""
import shutil
import tempfile
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from fake_fmp import FakeFmp

from quantlab.core import NY
from quantlab.core.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.data import load as load_mod
from quantlab.data import update as update_mod
from quantlab.data.load import last_settled_session, load
from quantlab.data.portal import DataPortal
from quantlab.data.providers.base import SourceError
from quantlab.data.store import Store
from quantlab.data.update import update, updated_through
from quantlab.testing import cases as K

FIRST = date(2021, 1, 4)


def ts(d):
    return pd.Timestamp(d)


def evening(d):
    return datetime(d.year, d.month, d.day, 18, 30, tzinfo=NY)


_LOADS: dict = {}           # the arguments of a load -> (its data directory, version, the calls it made), once per test process


def loaded(world, tmp_path, settings, last, first=FIRST, **kw):
    """Load the fake FMP's world from first to last into tmp_path/data. The same load (same arguments, same patched
    module settings) runs once per test process, and each test gets its own copy: a load takes about 2.4 s, a copy a few ms.
    The returned FakeFmp has the calls of the load in .calls, as if it had made them."""
    from quantlab.data.ingest import sectors, securities
    key = (str(world.root), first, last, repr(sorted(kw.items())),
           update_mod.RECHECK_GROUPS, sectors.GROUPS, securities.MAX_NEW, tuple(load_mod.BENCHMARKS))
    if key not in _LOADS:
        src = Path(tempfile.mkdtemp(prefix="ql-load-")) / "data"
        fake = FakeFmp(world, last)
        version = load(src, settings, first, last, source=fake.provider(), log=lambda m: None, **kw)
        _LOADS[key] = (src, version, list(fake.calls))
    src, version, calls = _LOADS[key]
    shutil.copytree(src, tmp_path / "data")
    fake = FakeFmp(world, last)
    fake.calls = list(calls)
    return Store(tmp_path / "data", version), fake


def sid_of(store, symbol):
    """The sids of the loaded data differ from the world's (reissued in ticker order), so look up by ticker."""
    y = store.read("symbols", where="symbol_fmp = ?", params=[symbol])
    return int(y["sid"].iloc[0])


def world_symbol(world, sid):
    y = world.read("symbols", where="sid = ? order by start_date desc", params=[sid])
    return y["symbol_fmp"].iloc[0]


# -- Load --

@pytest.fixture(scope="module")
def after_load(store, tmp_path_factory):
    """The world as of 2022-12-30, loading history since 2021-01-04. Shared by the whole module, read only."""
    from quantlab.core.settings import Settings
    tmp = tmp_path_factory.mktemp("loaded")
    return loaded(store, tmp, Settings(data_root=tmp / "data"), date(2022, 12, 30))


def test_load_securities(after_load, store):
    got, _ = after_load
    sec = got.read("securities").set_index("sid")
    sym = got.read("symbols").set_index("sid")
    assert [sym.at[i, "symbol_fmp"] for i in (1, 2, 3, 4)] == ["SPY", "RSP", "IWM", "QQQ"]     # the benchmark ETFs have fixed sids
    assert (sec.loc[[1, 2, 3, 4], "security_type"] == "etf").all()
    assert len(sec) == 83                                    # of 84, the IPO one only lists in 2023
    b, a = sid_of(got, "XYZ-B"), sid_of(got, "XYZ-A")
    assert sym.at[b, "symbol_pub"] == "XYZ.B" and sec.at[b, "share_class"] == "B"
    assert sec.at[a, "company_id"] == sec.at[b, "company_id"]
    adr = sid_of(got, world_symbol(store, K.ADR))
    assert sec.at[adr, "is_adr"] and got.read("prices_daily", where="sid = ?", params=[adr]).empty    # ADRs are only registered
    penny = sid_of(got, world_symbol(store, K.PENNY))
    assert sec.at[penny, "cik"] is None and sec.at[penny, "company_id"] == f"S{penny}"
    assert sym.at[sid_of(got, "NEWN"), "symbol_fmp"] == "NEWN"     # at the end of 2022 the world has only the new ticker


def test_load_prices_match_the_world(after_load, store):
    got, _ = after_load
    for world_sid in (K.SPY, K.SPLIT_4_FOR_1, K.REVERSE_SPLIT, K.DIVIDEND_PAYER, K.PENNY):
        sid = sid_of(got, world_symbol(store, world_sid))
        cols = ["date", "open", "high", "low", "close", "volume"]
        a = got.read("prices_daily", cols, "sid = ? order by date", [sid])
        b = store.read("prices_daily", cols, "sid = ? and date >= ? and date <= ? order by date",
                       [world_sid, FIRST, date(2022, 12, 30)])
        pd.testing.assert_frame_equal(a, b)
    assert (got.read("prices_daily")["known_date"] == got.read("prices_daily")["date"]).all()


def test_load_actions_caps_calendar(after_load, store):
    got, _ = after_load
    s = sid_of(got, world_symbol(store, K.SPLIT_4_FOR_1))
    sp = got.read("splits", where="sid = ?", params=[s])
    assert sp["ratio"].tolist() == [4.0] and sp["date"].iloc[0] == ts(K.SPLIT_DATE)
    r = sid_of(got, world_symbol(store, K.REVERSE_SPLIT))
    assert got.read("splits", where="sid = ?", params=[r])["ratio"].tolist() == [0.1]
    d = sid_of(got, world_symbol(store, K.DIVIDEND_PAYER))
    a = got.read("dividends", ["ex_date", "amount"], "sid = ? order by ex_date", [d])
    b = store.read("dividends", ["ex_date", "amount"], "sid = ? and ex_date >= ? and ex_date <= ? order by ex_date",
                   [K.DIVIDEND_PAYER, FIRST, date(2022, 12, 30)])
    pd.testing.assert_frame_equal(a, b)                      # it uses dividend (the raw amount), not adjDividend

    a = got.read("market_cap", ["date", "market_cap", "shares"], "sid = ? order by date", [s])
    b = store.read("market_cap", ["date", "market_cap", "shares"], "sid = ? and date >= ? and date <= ? order by date",
                   [K.SPLIT_4_FOR_1, FIRST, date(2022, 12, 30)])
    pd.testing.assert_frame_equal(a, b, rtol=1e-9)           # shares = market cap / close, also right across splits

    days = got.read("calendar", where="true order by date")
    want = store.read("calendar", where="date >= ? and date <= ? order by date", params=[FIRST, date(2022, 12, 30)])
    pd.testing.assert_frame_equal(days, want)
    assert updated_through(got) == date(2022, 12, 30)


def test_load_statements(after_load, store):
    got, _ = after_load
    sid = sid_of(got, world_symbol(store, K.SPLIT_4_FOR_1))
    cols = ["period_end", "version", "fiscal_year", "fiscal_period", "known_date", "known_imputed", "revenue",
            "net_income", "total_debt", "total_equity", "cfo"]
    a = got.read("statements", cols, "sid = ? and freq = 'Q' order by period_end", [sid])
    b = store.read("statements", cols, "sid = ? and freq = 'Q' and known_date <= ? order by period_end",
                   [K.SPLIT_4_FOR_1, date(2022, 12, 30)]).tail(len(a)).reset_index(drop=True)
    assert len(a) == 20                                      # load 2 years of history, take the latest 20 quarters
    pd.testing.assert_frame_equal(a, b, check_dtype=False)   # known dates are exactly the same as the world's (same received-time rule)

    p = sid_of(got, world_symbol(store, K.PLACEHOLDER))
    row = got.read("statements", where="sid = ? and period_end = ?", params=[p, K.PLACEHOLDER_PERIOD]).iloc[0]
    want = store.read("statements", where="sid = ? and period_end = ? and freq = 'Q'",
                      params=[K.PLACEHOLDER, K.PLACEHOLDER_PERIOD]).iloc[0]
    assert row["known_imputed"] and row["known_date"] == want["known_date"]      # placeholder received time: estimated as period end + 45 days

    r = sid_of(got, world_symbol(store, K.RESTATED))
    v = got.read("statements", where="sid = ? and period_end = ?", params=[r, K.RESTATED_PERIOD])
    world_v = store.read("statements", where="sid = ? and period_end = ? and freq = 'Q' order by version",
                         params=[K.RESTATED, K.RESTATED_PERIOD])
    assert v["version"].tolist() == [1]                      # loading history cannot see restatements: only one version,
    assert v["net_income"].iloc[0] == pytest.approx(world_v["net_income"].iloc[1])     # the numbers are the restated ones,
    assert v["known_date"].iloc[0] == world_v["known_date"].iloc[0]                    # the known date is the original one

    no = sid_of(got, world_symbol(store, K.NO_STATEMENTS))
    assert got.read("statements", where="sid = ?", params=[no]).empty
    assert got.read("statements", where="sid <= 4").empty   # benchmark ETFs get no statements
    assert (got.read("statements")["known_date"] <= ts("2022-12-30")).all()


def test_loaded_store_works_through_the_portal(after_load, store):
    """The loaded data can be read point-in-time: set the clock back to a day inside the load range, and securities, prices and statements are all there."""
    got, _ = after_load
    p = DataPortal(got, date(2021, 6, 1))
    assert len(p.securities()) == 83                         # a security exists from its first priced day, not from the day it was loaded
    sid = sid_of(got, world_symbol(store, K.SPLIT_4_FOR_1))
    assert len(p.prices([sid], bars=20)) == 20
    assert p.statements([sid], last=4)["q"].tolist() == [0, 1, 2, 3]
    assert p.market_cap([sid]).at[sid, "date"] == ts("2021-05-28")
    total = DataPortal(got).prices([sid], adjust="total")["close"].droplevel("sid")
    world = DataPortal(store, datetime(2022, 12, 30, 16, 0)).prices([K.SPLIT_4_FOR_1], first=FIRST, adjust="total")
    pd.testing.assert_series_equal(total, world["close"].droplevel("sid"), rtol=1e-12)     # the same after adjustment


@pytest.mark.slow
def test_load_resumes_after_an_interruption(store, tmp_path, settings):
    last = date(2021, 3, 31)
    fake = FakeFmp(store, last)
    fake.fail_after = 400
    with pytest.raises(SourceError):
        load(tmp_path / "data", settings, FIRST, last, source=fake.provider(), batch=20, log=lambda m: None)
    partly = Store(tmp_path / "data")
    import json
    assert 0 < partly.read("prices_daily")["sid"].nunique() < 82          # a few batches loaded, not finished; the committed ones are all there
    done = len(json.loads((tmp_path / "data" / "raw" / "_load.json").read_text())["done"])
    assert 0 < done < 82 and done % 20 == 0                  # only the fully fetched batches are recorded as "done" (20 securities per batch)
    again = FakeFmp(store, last)
    version = load(tmp_path / "data", settings, FIRST, last, source=again.provider(), batch=20, log=lambda m: None)
    full = Store(tmp_path / "data", version)
    assert full.read("prices_daily")["sid"].nunique() == 82  # of 83, only the ADR gets no prices
    price_calls = [q["symbol"] for e, q in again.calls if e == "historical-price-eod/non-split-adjusted"]
    assert len(price_calls) == 82 - done                     # finished ones are not reloaded; the half-fetched batch is loaded again
    assert again.unarchived(tmp_path / "data") == []         # #369: the listing and profiles were not archived
    assert updated_through(full) == last


def test_load_only_some_symbols(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2021, 3, 31), only=["C021", "XYZ-B"])
    assert sorted(got.read("symbols")["symbol_fmp"]) == ["C021", "IWM", "QQQ", "RSP", "SPY", "XYZ-B"]
    assert not [1 for e, _ in fake.calls if e == "company-screener"]      # with tickers given, the whole-market list is not fetched


def test_last_settled_session():
    assert last_settled_session(datetime(2026, 11, 18, 12, 0, tzinfo=NY)) == date(2026, 11, 17)     # during the session: yesterday
    assert last_settled_session(datetime(2026, 11, 18, 16, 10, tzinfo=NY)) == date(2026, 11, 17)    # just closed: not fetched yet
    assert last_settled_session(datetime(2026, 11, 18, 16, 30, tzinfo=NY)) == date(2026, 11, 18)
    assert last_settled_session(datetime(2026, 11, 21, 10, 0, tzinfo=NY)) == date(2026, 11, 20)     # Saturday: Friday


# -- Daily update --

@pytest.mark.slow
def test_update_one_day(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 3)
    fake.today = day
    fake.calls.clear()
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    assert report.day == day and report.version != got.version and report.fmp_calls == len(fake.calls)
    assert all(c.ok for c in report.checks), [c for c in report.checks if not c.ok]
    new = Store(got.root)
    assert new.version == report.version and updated_through(new) == day
    for world_sid in (K.SPY, K.SPLIT_4_FOR_1):
        sid = sid_of(new, world_symbol(store, world_sid))
        a = new.read("prices_daily", ["close", "volume"], "sid = ? and date = ?", [sid, day])
        b = store.read("prices_daily", ["close", "volume"], "sid = ? and date = ?", [world_sid, day])
        pd.testing.assert_frame_equal(a, b)
        a = new.read("market_cap", ["market_cap", "shares"], "sid = ? and date = ?", [sid, day])
        b = store.read("market_cap", ["market_cap", "shares"], "sid = ? and date = ?", [world_sid, day])
        pd.testing.assert_frame_equal(a, b, rtol=1e-9)
    assert new.manifest["raw"] and all((new.root / f).exists() for f in new.manifest["raw"])      # raw responses were kept on file
    assert got.read("calendar")["date"].max() == ts("2022-12-30")                                 # the old object is still the old version

    again = update(new, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)   # idempotent
    assert again.version == new.version and again.rows == {} and Store(got.root).version == new.version


@pytest.mark.slow
def test_update_fills_several_missed_days(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 9)                                   # 4 trading days missed in between
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    days = [d.date() for d in new.read("calendar", where="date > ? order by date", params=[date(2022, 12, 30)])["date"]]
    assert days == [date(2023, 1, 3), date(2023, 1, 4), date(2023, 1, 5), date(2023, 1, 6), date(2023, 1, 9)]
    sid = sid_of(new, "SPY")
    assert len(new.read("market_cap", where="sid = ? and date > ?", params=[sid, date(2022, 12, 30)])) == 5
    caps = new.read("market_cap", ["date", "market_cap"], "sid = ? and date > ? order by date", [sid, date(2022, 12, 30)])
    want = store.read("market_cap", ["date", "market_cap"], "sid = ? and date > ? and date <= ? order by date",
                      [K.SPY, date(2022, 12, 30), day])
    pd.testing.assert_frame_equal(caps, want, rtol=1e-9)     # for the missed days: shares carried over, market cap = shares x close


@pytest.mark.slow
def test_update_refuses_before_the_close_has_settled(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 3)
    fake.today = day
    fake.calls.clear()
    with pytest.raises(DataNotReady, match="16:30"):
        update(got, day, settings, source=fake.provider(), now=datetime(2023, 1, 3, 16, 10, tzinfo=NY), log=lambda m: None)
    assert fake.calls == [] and Store(got.root).version == got.version         # no API call at all


@pytest.mark.slow
def test_update_waits_when_fmp_has_no_data_for_the_day(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 3)                                   # the fake FMP is still at 12-30: no data for 1-3
    with pytest.raises(DataNotReady, match="SPY missing"):
        update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    assert Store(got.root).version == got.version


@pytest.mark.slow
def test_update_blocks_when_too_many_symbols_fail(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 3)
    fake.today = day
    fake.fail_symbols = {"C030", "C031", "C032", "C033"}     # 4 of 82 cannot be fetched: more than 2%
    with pytest.raises(DataCheckFailed, match=r"4 of .* could not be fetched") as e:
        update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    assert [c.name for c in e.value.checks if not c.ok] == ["prices.fetch_failures"]
    assert Store(got.root).version == got.version            # not committed


def test_update_needs_a_loaded_store_and_a_session(tmp_path, settings):
    empty = Store.init(tmp_path / "data")
    with pytest.raises(QuantLabError, match="first load"):
        update(empty, date(2023, 1, 3), settings, source=object())


@pytest.mark.slow
def test_update_rejects_a_holiday(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    with pytest.raises(QuantLabError, match="not a trading day"):
        update(got, date(2023, 1, 2), settings, source=fake.provider(), now=evening(date(2023, 1, 2)))


@pytest.mark.slow
def test_update_follows_a_rename(store, tmp_path, settings):
    """From 2021-06-01 OLDN is renamed NEWN: same sid, prices continue, and the old ticker's row ends on the previous trading day."""
    got, fake = loaded(store, tmp_path, settings, date(2021, 5, 28))
    sid = sid_of(got, K.OLD_SYMBOL)
    day = date(2021, 6, 1)
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    y = new.read("symbols", where="sid = ? order by start_date", params=[sid])
    assert y["symbol_fmp"].tolist() == [K.OLD_SYMBOL, "NEWN"]
    assert y["end_date"].iloc[0] == ts("2021-05-28") and pd.isna(y["end_date"].iloc[1])
    assert y["start_date"].iloc[1] == ts(day) and y["known_date"].iloc[1] == ts(day)
    assert len(new.read("securities")) == len(got.read("securities"))          # no extra security
    assert len(new.read("prices_daily", where="sid = ? and date = ?", params=[sid, day])) == 1
    p = DataPortal(new)
    assert p.symbols([sid]).iloc[0] == "NEWN" and DataPortal(new, date(2021, 5, 28)).symbols([sid]).iloc[0] == K.OLD_SYMBOL


@pytest.mark.slow
def test_update_picks_up_a_new_listing(store, tmp_path, settings):
    """The one listed on 2023-09-01: gets a new sid, has prices, market cap and statements from its listing day, and records a "new security" issue."""
    got, fake = loaded(store, tmp_path, settings, date(2023, 8, 31), first=date(2022, 1, 3))
    day = date(2023, 9, 1)
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    symbol = world_symbol(store, K.IPO)
    sid = sid_of(new, symbol)
    assert sid == int(got.read("securities")["sid"].max()) + 1
    sec = new.read("securities").set_index("sid")
    assert sec.at[sid, "first_date"] == ts(day) and sec.at[sid, "known_date"] == ts(day)
    assert len(new.read("prices_daily", where="sid = ?", params=[sid])) == 1
    assert len(new.read("market_cap", where="sid = ?", params=[sid])) == 1
    assert len(new.read("statements", where="sid = ?", params=[sid])) >= 3     # the few statements before listing were fetched too
    assert [(i["kind"], i["sid"], i["detail"]["symbol"]) for i in report.issues] == [("new_security", sid, symbol)]


def test_update_takes_the_whole_history_of_an_etf_added_to_the_list(store, tmp_path, settings, monkeypatch):
    """An ETF newly named in ingest.ETFS (the screener never lists ETFs): the next update registers it and fetches its
    prices, dividends and market cap from the first day of the calendar. A stock first seen the same day gets NEW_HISTORY_DAYS."""
    from quantlab.data.ingest import securities
    without = ["SPY", "IWM", "QQQ"]                          # RSP plays the ETF that is added later
    monkeypatch.setattr(load_mod, "BENCHMARKS", without)
    monkeypatch.setattr(securities, "BENCHMARKS", without)
    monkeypatch.setattr(update_mod, "NEW_HISTORY_DAYS", 30)
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), only=["C021"])
    monkeypatch.setattr(securities, "ETFS", ["RSP"])
    fake.hide_from_screener = set(fake.sym["symbol_fmp"]) - {"C021", "C022"}      # C022 is the new stock
    # the fake ETFs pay nothing, so give this one two dividends: one long ago, one lately
    paid = pd.DataFrame({"sid": K.RSP, "ex_date": [ts("2021-03-19"), ts("2022-12-16")], "amount": [0.25, 0.5]})
    fake.dividends = pd.concat([fake.dividends[fake.dividends["sid"] != K.RSP], paid.assign(known_date=paid["ex_date"])],
                               ignore_index=True)
    day = date(2023, 1, 3)
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    etf, stock = sid_of(new, "RSP"), sid_of(new, "C022")
    assert {i["sid"] for i in report.issues if i["kind"] == "new_security"} == {etf, stock}
    assert new.read("securities").set_index("sid").at[etf, "security_type"] == "etf"
    for table in ("prices_daily", "market_cap"):
        a = new.read(table, where="sid = ? order by date", params=[etf])
        b = store.read(table, where="sid = ? and date >= ? and date <= ? order by date", params=[K.RSP, FIRST, day])
        pd.testing.assert_frame_equal(a.drop(columns="sid"), b.drop(columns="sid"), rtol=1e-9)
        assert new.read(table, where="sid = ?", params=[stock])["date"].min() >= ts("2022-12-01")
    assert new.read("dividends", where="sid = ? order by ex_date", params=[etf])["amount"].tolist() == [0.25, 0.5]
    assert new.read("statements", where="sid = ?", params=[etf]).empty


@pytest.mark.slow
def test_update_survives_a_delisting(store, tmp_path, settings):
    """The delisted one has no prices after 2023-06-30: the update goes on as usual, and the coverage check is not affected by one security."""
    got, fake = loaded(store, tmp_path, settings, date(2023, 6, 30), first=date(2022, 1, 3))
    day = date(2023, 7, 3)
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    sid = sid_of(new, world_symbol(store, K.DELISTED))
    assert new.read("prices_daily", where="sid = ? and date = ?", params=[sid, day]).empty
    assert next(c for c in report.checks if c.name == "prices.coverage").ok


@pytest.mark.slow
def test_update_records_a_restatement_as_a_new_version(store, tmp_path, settings, monkeypatch):
    """The world's company restates its 2021 Q2 statement on 2022-03-15. That day's update notices the numbers changed: it appends version 2, with the known date being the discovery day."""
    monkeypatch.setattr(update_mod, "RECHECK_GROUPS", 1)     # recheck all securities every day (normally 1/60 per day)
    got, fake = loaded(store, tmp_path, settings, date(2022, 3, 14))
    sid = sid_of(got, world_symbol(store, K.RESTATED))
    before = got.read("statements", where="sid = ? and period_end = ?", params=[sid, K.RESTATED_PERIOD])
    assert before["version"].tolist() == [1]
    day = date(2022, 3, 15)
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    v = new.read("statements", where="sid = ? and period_end = ? order by version", params=[sid, K.RESTATED_PERIOD])
    assert v["version"].tolist() == [1, 2]
    assert v["net_income"].iloc[1] == pytest.approx(v["net_income"].iloc[0] * 0.8)
    assert v["known_date"].iloc[1] == ts(day) and v["known_date"].iloc[0] == before["known_date"].iloc[0]
    quarterly = lambda s: len(s.read("statements", where="freq = 'Q'"))          # noqa: E731
    assert quarterly(new) == quarterly(got) + 1              # other companies and other periods did not change, not one extra row written (the annual report is fetched for the first time)
    p = DataPortal(new, day)                                 # before the open that day we still see the first version, after the close the second
    assert p.statements([sid], last=8, columns=["net_income"]).query("period_end == @v.period_end[0]")["version"].iloc[0] == 1
    late = DataPortal(new, evening(day))
    assert late.statements([sid], last=8, columns=["net_income"]).query("period_end == @v.period_end[0]")["version"].iloc[0] == 2


def test_update_takes_only_a_few_new_securities_at_a_time(store, tmp_path, settings, monkeypatch):
    """The warehouse holds only a few securities, but the list has dozens never seen: one update admits only a part, so the update does not turn into a load."""
    from quantlab.data.ingest import sectors, securities
    monkeypatch.setattr(securities, "MAX_NEW", 3)
    monkeypatch.setattr(securities, "ETFS", [])              # the fake FMP does not know them
    monkeypatch.setattr(sectors, "GROUPS", 10 ** 6)          # the sector rotation does not reach any security this time
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), only=["C021", "C022"])
    day = date(2023, 1, 3)
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    assert len(new.read("securities")) == len(got.read("securities")) + 3
    assert [i["kind"] for i in report.issues].count("new_security") == 3
    too_many = next(i for i in report.issues if i["kind"] == "too_many_new")
    assert too_many["detail"]["taken"] == 3 and too_many["detail"]["count"] > 50
    assert len([1 for e, _ in fake.calls if e == "profile"]) == 6 + 3          # 6 at load time, only 3 queried this time


def test_update_without_discovery_touches_only_known_securities(store, tmp_path, settings, monkeypatch):
    from quantlab.data.ingest import sectors
    monkeypatch.setattr(sectors, "GROUPS", 10 ** 6)          # the sector rotation does not reach any security this time
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), only=["C021", "C022"])
    day = date(2023, 1, 3)
    fake.today = day
    fake.calls.clear()
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None, discover=False)
    assert len(Store(got.root, report.version).read("securities")) == 6 and report.issues == []
    assert not [1 for e, _ in fake.calls if e in ("company-screener", "profile", "symbol-change")]
    assert len([1 for e, _ in fake.calls if e == "historical-price-eod/non-split-adjusted"]) == 6
    assert not [1 for e, _ in fake.calls if e == "market-capitalization-batch"]        # does not match the history endpoint, so not used
    assert len([1 for e, _ in fake.calls if e == "historical-market-capitalization"]) == 6


@pytest.mark.slow
def test_load_resumes_even_when_the_default_range_has_moved(store, tmp_path, settings):
    """Stopped half-way through loading, run again a few days later: the default start and end have moved later, but loading still continues, reusing the previous range."""
    import json
    fake = FakeFmp(store, date(2021, 3, 31))
    fake.fail_after = 400
    with pytest.raises(SourceError):
        load(tmp_path / "data", settings, FIRST, date(2021, 3, 31), source=fake.provider(), batch=20, log=lambda m: None)
    saved = json.loads((tmp_path / "data" / "raw" / "_load.json").read_text())
    assert saved["first"] == "2021-01-04" and saved["last"] == "2021-03-31" and saved["done"]

    later = FakeFmp(store, date(2021, 4, 9))                 # a bit more than a week later
    messages = []
    version = load(tmp_path / "data", settings, date(2021, 1, 12), date(2021, 4, 9), source=later.provider(), batch=20,
                   log=messages.append)
    assert any("Resuming the last load" in m and "2021-01-04 to 2021-03-31" in m for m in messages)
    got = Store(tmp_path / "data", version)
    per_sid = got.sql("select sid, min(date) as lo, max(date) as hi from prices_daily group by sid")
    assert (per_sid["lo"] == ts("2021-01-04")).all() and (per_sid["hi"] == ts("2021-03-31")).all()     # every security has the same range
    assert len([1 for e, _ in later.calls if e == "historical-price-eod/non-split-adjusted"]) == 82 - len(saved["done"])

    wider = FakeFmp(store, date(2021, 4, 9))                 # the start is extended earlier: what was loaded last time does not cover it, so start over
    load(tmp_path / "data", settings, date(2020, 6, 1), date(2021, 4, 9), source=wider.provider(), batch=40, log=lambda m: None)
    assert len([1 for e, _ in wider.calls if e == "historical-price-eod/non-split-adjusted"]) == 82


# -- Split date does not match the price --

def _closes(sid, rows):
    return pd.DataFrame({"sid": sid, "date": pd.to_datetime([d for d, _ in rows]), "close": [c for _, c in rows]})


def test_settle_splits():
    """The price did not jump on the split date FMP recorded: those in the last two trading days are not written yet; if it jumped within a few days around it, write it on that day; older ones are written as is, so the check blocks them."""
    from quantlab.data.update import settle_splits
    sessions = [date(2026, 11, d) for d in (10, 11, 12, 13, 16, 17, 18, 19)]
    cols = ["sid", "date", "ratio", "known_date"]
    split = lambda sid, d, r: [sid, pd.Timestamp(d), r, pd.Timestamp(d)]       # noqa: E731
    flat = [(f"2026-11-1{d}", 0.2) for d in (0, 1, 2, 3, 6, 7, 8, 9)]
    closes = pd.concat([
        _closes(1, [("2026-11-17", 10.0), ("2026-11-18", 2.5), ("2026-11-19", 2.6)]),        # 1-for-4 split, jumped on 11-18
        _closes(2, flat),                                                                     # 1-for-20 reverse split, has not jumped up to today
        _closes(3, flat[:6] + [("2026-11-18", 4.0), ("2026-11-19", 4.1)]),                    # 1-for-20 reverse split, jumped one day late (11-18)
        _closes(4, flat),                                                                     # should have jumped long ago, did not
    ])
    got = pd.DataFrame([split(1, "2026-11-18", 4.0), split(2, "2026-11-19", 0.05), split(3, "2026-11-17", 0.05),
                        split(4, "2026-11-11", 0.5), split(5, "2026-11-12", 2.0)], columns=cols)
    have = pd.DataFrame({"sid": [5], "date": pd.to_datetime(["2026-11-12"]), "ratio": [2.0]})       # sid 5 is already in the store
    out, notes = settle_splits(got, have, closes, sessions)
    assert sorted((int(r.sid), r.date.date().isoformat()) for r in out.itertuples()) == \
        [(1, "2026-11-18"), (3, "2026-11-18"), (4, "2026-11-11")]
    assert out.set_index("sid").at[3, "known_date"] == pd.Timestamp("2026-11-18")
    assert {(n["kind"], n["sid"]) for n in notes} == {("split_pending", 2), ("split_redated", 3)}
    # the next day FMP still remembers 11-17: the store already has 11-18 with the changed date, so a second one is not written
    again, notes = settle_splits(got[got["sid"] == 3], out[["sid", "date", "ratio"]], closes, sessions)
    assert again.empty and notes == []


@pytest.mark.slow
def test_update_fetches_fama_french_weekly_and_never_blocks(store, tmp_path, settings):
    """Fetch Fama-French once on the first trading day of each week (or when the table does not exist yet); not on other days of the same week; if it cannot be fetched only an issue is recorded, and the update is still committed."""
    from test_french import TEXTS, zipped
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    calls = []

    def get(name):
        calls.append(name)
        return zipped(TEXTS)(name)

    def broken(name):
        raise OSError("site cannot be opened")

    day = date(2023, 1, 3)                                    # Jan 2 is a market holiday: the first trading day of this week
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=evening(day), log=lambda m: None, french_get=get)
    ff = Store(got.root).read("ff_factors")
    assert len(calls) == 4 and len(ff) == 5 and (ff["known_date"] == ts(day)).all()
    assert report.rows["ff_factors"] == 5

    day = date(2023, 1, 4)                                    # same week: not fetched
    fake.today = day
    update(Store(got.root), day, settings, source=fake.provider(), now=evening(day), log=lambda m: None, french_get=broken)

    day = date(2023, 1, 9)                                    # the first trading day of the next week, the site is broken
    fake.today = day
    for d in (date(2023, 1, 5), date(2023, 1, 6), day):
        fake.today = d
        report = update(Store(got.root), d, settings, source=fake.provider(), now=evening(d), log=lambda m: None,
                        french_get=broken)
    assert updated_through(Store(got.root)) == day
    assert [i["kind"] for i in report.issues if i["kind"].startswith("ff_")] == ["ff_fetch_failed"]
