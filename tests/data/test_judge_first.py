"""Nothing suspect gets into the data unjudged. Without verdicts to keep (reviews=None) a split that doesn't move the
price stops the update; with them (every real run) the split is left out, as is a suspect value, and the update
goes on (quantlab/data/settle.py, 2026-12-15). A person's verdict always wins: real lets the split in, wrong leaves it out."""
from datetime import date, datetime

import pandas as pd
import pytest
from test_pipeline import loaded as load_world

from quantlab.core import NY
from quantlab.core.errors import DataCheckFailed
from quantlab.data.portal import DataPortal
from quantlab.data.quality import MemoryReviews, not_stocks
from quantlab.data.store import Store
from quantlab.data.update import update
from quantlab.testing import cases as K


def test_drop_removes_a_table_from_the_new_version_only(fresh_store):
    """Txn.drop: how the update removes the old quarantine table (no longer registered) from the data."""
    txn = fresh_store.begin("drop")
    txn.drop("ratings")
    s = Store(fresh_store.root, txn.commit())
    assert not s.has("ratings") and fresh_store.has("ratings")


# -- End to end: fake FMP -> daily update --

def _evening(d):
    return datetime(d.year, d.month, d.day, 18, 30, tzinfo=NY)


def _sid(store, symbol):
    return int(store.read("symbols", where="symbol_fmp = ?", params=[symbol])["sid"].iloc[0])


@pytest.fixture
def loaded(store, tmp_path, settings):
    """Loaded up to 2022-05-26, a few days before the world's 4-for-1 split on 2022-06-01."""
    got, fake = load_world(store, tmp_path, settings, date(2022, 5, 26), first=date(2021, 1, 4))    # loaded once, copied per test
    symbol = store.read("symbols", where="sid = ?", params=[K.SPLIT_4_FOR_1])["symbol_fmp"].iloc[0]
    return got, fake, symbol


def _run(got, fake, day, settings, **kw):
    fake.today = day
    report = update(got, day, settings, source=fake.provider(), now=_evening(day), log=lambda m: None, **kw)
    return report, Store(got.root, report.version)


def _stopped(got, fake, day, settings, **kw):
    with pytest.raises(DataCheckFailed) as e:
        _run(got, fake, day, settings, **kw)
    assert Store(got.root).version == got.version                                 # nothing committed
    return [c for c in e.value.checks if c.level == "block" and not c.ok]


@pytest.mark.slow
def test_a_wrong_split_stops_the_update_until_judged_real(loaded, settings):
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0       # FMP records the split wrongly (no day fits it)
    sid = _sid(got, symbol)
    [bad] = _stopped(got, fake, date(2022, 6, 6), settings)                     # one problem, one item to judge
    assert bad.name == "splits.consistent" and [(i["sid"], i["day"]) for i in bad.items] == [(sid, "2022-06-01")]
    assert _stopped(got, fake, date(2022, 6, 6), settings)                       # unjudged: stopped again
    reviews = MemoryReviews()
    reviews.set("split", sid, date(2022, 6, 1), "real")                         # a person says the data is right
    _, s = _run(got, fake, date(2022, 6, 6), settings, reviews=reviews)
    assert s.read("splits", where="sid = ?", params=[sid])["ratio"].tolist() == [10.0]
    assert sid in DataPortal(s).securities().index


@pytest.mark.slow
def test_a_split_judged_wrong_is_left_out_of_the_data(loaded, settings):
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0
    sid = _sid(got, symbol)
    reviews = MemoryReviews()
    reviews.set("split", sid, date(2022, 6, 1), "wrong")
    # the price did split 4-for-1, so with no split at all the cap no longer matches reported shares x close: the cap
    # is left out by default, and the update goes through
    _, s = _run(got, fake, date(2022, 6, 6), settings, reviews=reviews)
    assert s.read("splits", where="sid = ?", params=[sid]).empty
    caps = reviews.verdicts("cap")
    assert set(caps["sid"]) == {sid} and set(caps["verdict"]) == {"wrong"}
    _, s = _run(s, fake, date(2022, 6, 7), settings, reviews=reviews)            # the next day's refetch doesn't bring it back
    assert s.read("splits", where="sid = ?", params=[sid]).empty


@pytest.mark.slow
def test_the_source_fixing_the_split_lets_the_update_through(loaded, settings):
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0
    _stopped(got, fake, date(2022, 6, 6), settings)
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 4.0        # nothing was committed: the next run refetches
    _, s = _run(got, fake, date(2022, 6, 6), settings)
    assert s.read("splits", where="sid = ?", params=[_sid(s, symbol)])["ratio"].tolist() == [4.0]


@pytest.mark.slow
def test_a_dividend_above_the_price_is_left_out_by_the_update(loaded, settings):
    """FMP sends a dividend 30x the close (WHLR, 2017): without verdicts to keep the update stops on it; with them it is
    left out (unjudged) and the update goes on, and no read returns it, so no backtest pays it."""
    got, fake, _ = loaded
    symbol = fake.sym[fake.sym["sid"] == K.DIVIDEND_PAYER]["symbol_fmp"].iloc[-1]
    sid, ex = _sid(got, symbol), pd.Timestamp("2022-05-27")
    close = got.read("prices_daily", ["close"], "sid = ? and date = '2022-05-26'", [sid])["close"].iloc[0]
    fake.dividends = pd.concat([fake.dividends, pd.DataFrame(
        {"sid": [K.DIVIDEND_PAYER], "ex_date": [ex], "amount": [30 * float(close)], "known_date": [ex]})], ignore_index=True)
    [bad] = _stopped(got, fake, date(2022, 5, 27), settings)
    assert bad.name == "dividends.suspects" and [(i["sid"], i["day"]) for i in bad.items] == [(sid, "2022-05-27")]
    reviews = MemoryReviews()
    _, s = _run(got, fake, date(2022, 5, 27), settings, reviews=reviews)
    assert reviews.verdicts("dividend")[["sid", "verdict"]].values.tolist() == [[sid, "wrong"]]
    assert s.read("wrong_values")[["kind", "sid"]].values.tolist() == [["dividend", sid]]
    assert s.read("dividends", where="sid = ? and ex_date = ?", params=[sid, ex.date()])["amount"].iloc[0] > close
    assert DataPortal(s).rows_on("dividends", ex.date(), [sid], ["amount"]).empty      # in the data, never read


def test_data_check_passes_the_database_verdicts(store, monkeypatch, capsys):
    """#369: ql admin data check ignored verdicts, so a split judged real still showed as a failure."""
    from quantlab import cli
    from quantlab.data import quality
    seen = []
    monkeypatch.setattr(quality, "run_checks", lambda s, day, **kw: seen.append(kw.get("reviews")) or [])
    monkeypatch.setenv("QUANTLAB_DATA", str(store.root))
    assert cli.main(["admin", "data", "check"]) == 0
    assert isinstance(seen[-1], quality.FileReviews)            # reviews.csv beside the data, read only when needed


# -- Values a reviewer judged wrong (the wrong_values table) --

@pytest.mark.slow
def test_a_value_judged_wrong_is_blank_in_every_read_after_the_next_update(loaded, settings):
    """The verdict lives in reviews.csv beside the data; the daily update copies it into the data version, so every DataPortal (the
    pipeline's features, a laptop's backtest) leaves the value out, with no reviews argument."""
    got, fake, symbol = loaded
    sid = _sid(got, symbol)
    day = date(2022, 5, 25)
    reviews = MemoryReviews()
    reviews.set("price", sid, day, "wrong")
    reviews.set("cap", sid, day, "wrong")
    reviews.set("price", sid, date(2022, 5, 24), "real")                       # only "wrong" verdicts count

    def close(s):
        return DataPortal(s).prices([sid], ("close",), first=day, last=day, adjust="raw")["close"]

    assert close(got).notna().all()                                             # judged, but not yet in the data
    _, s = _run(got, fake, date(2022, 5, 27), settings, reviews=reviews)
    assert s.read("wrong_values")[["kind", "sid"]].values.tolist() == [["cap", sid], ["price", sid]]
    assert close(s).isna().all()
    assert DataPortal(s, date(2022, 5, 26)).market_cap([sid]).at[sid, "date"] == pd.Timestamp("2022-05-24")   # the day before
    neighbours = DataPortal(s).prices([sid], ("close",), first=date(2022, 5, 24), last=date(2022, 5, 26), adjust="raw")
    assert neighbours["close"].notna().sum() == 2                                # only the judged day is blank

    reviews.set("price", sid, day, "real")                                       # a reviewer changes their mind
    reviews.set("cap", sid, day, "real")
    _, s = _run(s, fake, date(2022, 5, 31), settings, reviews=reviews)
    assert s.read("wrong_values").empty and close(s).notna().all()


def test_without_the_table_nothing_is_blanked(store):
    assert not store.has("wrong_values") and DataPortal(store).reviews is None


@pytest.mark.slow
def test_a_stock_still_listed_with_a_price_gap_is_not_delisted(loaded, settings):
    """Prices stop for 5+ sessions but the ticker is still on FMP's list (a halt): a price_gap issue, no delisting.
    Guards the 2026-12-01 bug where a variable for the quarantine list overwrote the list of today's tickers, so every gap
    looked delisted."""
    got, fake, _ = loaded
    gap = K.DIVIDEND_PAYER
    symbol = fake.sym[fake.sym["sid"] == gap]["symbol_fmp"].iloc[-1]
    fake.px = fake.px[~((fake.px["sid"] == gap) & (fake.px["date"] > pd.Timestamp("2022-05-26")))]
    s, issues = got, []
    for day in (date(2022, 5, 27), date(2022, 5, 31), date(2022, 6, 1), date(2022, 6, 2), date(2022, 6, 3),
                date(2022, 6, 6), date(2022, 6, 7)):
        report, s = _run(s, fake, day, settings)
        issues += report.issues
    sid = _sid(s, symbol)
    assert sid not in set(s.read("delistings")["sid"])
    assert pd.isna(s.read("securities").set_index("sid").at[sid, "last_date"])
    assert ("price_gap", sid) in [(i["kind"], i["sid"]) for i in issues]
    assert "delisted" not in [i["kind"] for i in issues]


@pytest.mark.slow
def test_a_split_that_doesnt_add_up_is_left_out_and_a_person_can_put_it_back(loaded, settings):
    """Unjudged, the split record is left out and the stock stays (2026-12-15: setting the stock aside would have
    dropped 71 listed stocks). A person who then judges it real gets it fetched again and written back."""
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0
    sid = _sid(got, symbol)
    reviews = MemoryReviews()
    _, s = _run(got, fake, date(2022, 6, 6), settings, reviews=reviews)          # goes through, no person needed
    assert s.read("splits", where="sid = ?", params=[sid]).empty and not not_stocks(reviews)
    assert s.read("securities", where="sid = ?", params=[sid])["security_type"].tolist() == ["common"]
    reviews.set("split", sid, date(2022, 6, 1), "real")                         # a person: the split is right
    _, s = _run(s, fake, date(2022, 6, 7), settings, reviews=reviews)
    assert s.read("splits", where="sid = ?", params=[sid])["ratio"].tolist() == [10.0]
