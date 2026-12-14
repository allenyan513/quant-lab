"""Quarantine (quantlab/data/quarantine.py): a stock whose data fails a per-stock check is left out of every read, and the
daily update carries on instead of stopping; a later refetch that fixes it, or a human judging the split real, releases it."""
from datetime import date, datetime

import pandas as pd
import pytest
from test_pipeline import loaded as load_world

from quantlab.core import NY
from quantlab.core.errors import DataCheckFailed
from quantlab.data import quarantine as Q
from quantlab.data.portal import DataPortal
from quantlab.data.quality import CheckResult, MemoryReviews
from quantlab.data.store import Store
from quantlab.data.update import update
from quantlab.testing import cases as K


def _quarantine(store: Store, sids) -> Store:
    txn = store.begin("quarantine")
    txn.write("quarantine", pd.DataFrame({"sid": list(sids), "since": [date(2024, 12, 31)] * len(sids),
                                          "day": [date(2024, 12, 30)] * len(sids), "check_name": "splits.consistent",
                                          "detail": "test"}))
    return Store(store.root, txn.commit())


def test_a_quarantined_stock_is_left_out_of_every_read(fresh_store):
    gone = K.SPLIT_4_FOR_1
    s = _quarantine(fresh_store, [gone])
    p, all_ = DataPortal(s), DataPortal(s, quarantined=True)
    assert gone not in p.securities().index and gone in all_.securities().index
    assert gone not in set(p.prices(fields=("close",)).index.get_level_values("sid"))
    assert gone not in p.price_matrix().columns and gone in all_.price_matrix().columns
    assert gone not in p.market_cap().index and gone not in set(p.statements()["sid"])
    assert gone not in p.sectors().index and gone not in set(p.earnings()["sid"])
    assert p.prices_on([gone], K.SPLIT_DATE).empty and len(all_.prices_on([gone], K.SPLIT_DATE)) == 1   # the broker's reads too
    assert p.rows_on("splits", K.SPLIT_DATE, [gone], ["sid"]).empty and len(all_.rows_on("splits", K.SPLIT_DATE, [gone], ["sid"])) == 1
    assert gone not in p.features(grid="M").index and gone in all_.features(grid="M", only_universe=False).index
    assert p.sids([p.at(date(2024, 12, 31)).symbols([K.SPY]).iloc[0]]).tolist() == [K.SPY]       # others unaffected
    assert gone not in p.at(date(2022, 6, 3)).securities().index                                  # at() keeps hiding it
    assert gone in all_.at(date(2022, 6, 3)).securities().index
    assert K.SPY in p.securities().index and len(p.securities()) == len(all_.securities()) - 1


def test_replace_splits_keeps_rows_before_the_window():
    have = pd.DataFrame({"sid": [5, 5, 6], "date": pd.to_datetime(["2020-01-02", "2022-06-01", "2022-06-01"]),
                         "ratio": [2.0, 1.5, 0.1], "known_date": pd.to_datetime(["2020-01-02", "2022-06-01", "2022-06-01"])})
    fetched = pd.DataFrame({"sid": [5, 5], "date": pd.to_datetime(["2019-12-31", "2022-06-02"]), "ratio": [3.0, 4.0],
                            "known_date": pd.to_datetime(["2019-12-31", "2022-06-02"])})
    out = Q.replace_splits(have, fetched, [5], date(2022, 5, 1)).sort_values(["sid", "date"])
    assert out[["sid", "ratio"]].values.tolist() == [[5, 2.0], [5, 4.0], [6, 0.1]]   # old row kept, window replaced, other stock untouched


def _failed(*sids, day="2022-06-01"):
    items = tuple({"kind": "split", "sid": s, "symbol": f"S{s}", "day": day, "ratio": 1.5, "close": 10.0,
                   "prev_close": 2.0, "move": 7.5} for s in sids)
    return CheckResult("splits.consistent", "warn", False, "bad", items, isolate=True)


def test_settle_adds_keeps_and_stops_when_too_many(store):
    listed = Q.current(store)
    out, issues, stop = Q.settle(store, listed, [_failed(5, 6)], date(2022, 6, 3))
    assert out["sid"].tolist() == [5, 6] and stop is None
    assert [i["kind"] for i in issues] == ["quarantined", "quarantined"] and "7.50x" in out["detail"].iloc[0]
    # a non-isolating failed check names no stock to quarantine
    assert Q.settle(store, listed, [CheckResult("prices.coverage", "block", False, "low")], date(2022, 6, 3))[0].empty
    many = _failed(*range(100, 100 + Q.MAX_NEW + 1))
    _, _, stop = Q.settle(store, listed, [many], date(2022, 6, 3))
    assert stop is not None and stop.level == "block" and not stop.ok and f"at most {Q.MAX_NEW}" in stop.detail


def test_settle_releases_a_listed_stock_whose_splits_now_add_up(store):
    """The fake world's 4-for-1 split on 2022-06-01 adds up: a stock listed for it is released on the next update."""
    listed = pd.DataFrame({"sid": [K.SPLIT_4_FOR_1], "since": pd.to_datetime(["2022-06-01"]),
                           "day": pd.to_datetime(["2022-06-01"]), "check_name": "splits.consistent", "detail": "x"})
    out, issues, _ = Q.settle(store, listed, [], date(2022, 6, 3))
    assert out.empty and issues == [{"kind": "quarantine_released", "sid": K.SPLIT_4_FOR_1, "detail": {"day": "2022-06-03"}}]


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
    report = update(got, day, settings, fmp=fake.client(), now=_evening(day), log=lambda m: None, **kw)
    return report, Store(got.root, report.version)


@pytest.mark.slow
def test_a_wrong_split_quarantines_its_stock_and_the_update_goes_on(loaded, settings):
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0       # FMP records the split wrongly (no day fits it)
    report, s = _run(got, fake, date(2022, 6, 6), settings)                     # committed, not stopped
    sid = _sid(s, symbol)
    assert Q.current(s)["sid"].tolist() == [sid] and Q.current(s)["since"].tolist() == [pd.Timestamp("2022-06-06")]
    assert [(i["kind"], i["sid"]) for i in report.issues if i["kind"].startswith("quarantine")] == [("quarantined", sid)]
    assert sid not in DataPortal(s).securities().index and sid in DataPortal(s, quarantined=True).securities().index

    report, s = _run(s, fake, date(2022, 6, 7), settings)                       # FMP still wrong: stays, since unchanged
    assert Q.current(s)["since"].tolist() == [pd.Timestamp("2022-06-06")]
    assert not [i for i in report.issues if i["kind"].startswith("quarantine")]

    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 4.0        # FMP fixes it: the refetch picks it up
    report, s = _run(s, fake, date(2022, 6, 8), settings)
    assert Q.current(s).empty and ("quarantine_released", sid) in [(i["kind"], i["sid"]) for i in report.issues]
    assert s.read("splits", where="sid = ?", params=[sid])["ratio"].tolist() == [4.0]
    assert sid in DataPortal(s).securities().index


@pytest.mark.slow
def test_a_split_judged_real_releases_the_stock(loaded, settings):
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0
    _, s = _run(got, fake, date(2022, 6, 6), settings)
    sid = _sid(s, symbol)
    reviews = MemoryReviews()
    reviews.set("split", sid, date(2022, 6, 1), "real")                         # a human says the data is right
    _, s = _run(s, fake, date(2022, 6, 7), settings, reviews=reviews)
    assert Q.current(s).empty and sid in DataPortal(s).securities().index


@pytest.mark.slow
def test_too_many_new_quarantines_stop_the_update(loaded, settings, monkeypatch):
    got, fake, _ = loaded
    monkeypatch.setattr(Q, "MAX_NEW", 0)
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0
    with pytest.raises(DataCheckFailed) as e:
        _run(got, fake, date(2022, 6, 6), settings)
    assert [c.name for c in e.value.checks if c.level == "block" and not c.ok] == ["quarantine.size"]
    assert Store(got.root).version == got.version                                 # not committed
    assert not [i for i in e.value.issues if i["kind"].startswith("quarantine")]  # #369: so no stock was quarantined


def test_the_split_queue_keeps_a_stock_as_long_as_it_is_quarantined(fresh_store, monkeypatch, capsys):
    """#369: the split queue read only the latest split check (10 days back), so a stock still quarantined fell off it.
    It is now the quarantine list: unjudged split quarantines, whatever the latest check said; once judged, gone."""
    from quantlab import cli
    sid = K.SPLIT_4_FOR_1
    s = _quarantine(fresh_store, [sid])
    other = s.begin("another check")
    other.write("quarantine", pd.concat([Q.current(s), pd.DataFrame(
        {"sid": [K.DELISTED], "since": [date(2024, 12, 31)], "day": [date(2024, 12, 30)], "check_name": ["other.check"],
         "detail": ["x"]})], ignore_index=True))
    s = Store(s.root, other.commit())
    q = Q.unjudged_splits(s, MemoryReviews())
    assert q[["sid", "date", "last_date", "days", "reason"]].values.tolist() == [
        [sid, pd.Timestamp("2024-12-30"), pd.Timestamp("2024-12-30"), 1, "test"]]          # only the split check's
    assert list(q.columns) == Q.SUSPECT_COLUMNS and q["symbol"].iloc[0]
    reviews = MemoryReviews()
    reviews.set("split", sid, date(2024, 12, 30), "wrong")
    assert Q.unjudged_splits(s, reviews).empty and len(Q.unjudged_splits(s)) == 1         # no reviews: judged ones too
    assert Q.unjudged_splits(fresh_store, MemoryReviews()).empty                          # nothing quarantined
    monkeypatch.setenv("QUANTLAB_DATA", str(s.root))
    monkeypatch.delenv("QUANTLAB_DATABASE_URL", raising=False)                                # works without a database now
    assert cli.main(["admin", "data", "suspects", "--kind", "split"]) == 0
    assert "sid " + str(sid) in capsys.readouterr().out


def test_data_check_passes_the_database_verdicts(store, monkeypatch, capsys):
    """#369: ql admin data check ignored verdicts, so a split judged real still showed as a failure."""
    from quantlab import cli
    from quantlab.data import quality
    seen = []
    monkeypatch.setattr(quality, "run_checks", lambda s, day, **kw: seen.append(kw.get("reviews")) or [])
    monkeypatch.setenv("QUANTLAB_DATA", str(store.root))
    monkeypatch.delenv("QUANTLAB_DATABASE_URL", raising=False)
    assert cli.main(["admin", "data", "check"]) == 0
    assert seen == [None] and "No database configured" in capsys.readouterr().err
    monkeypatch.setenv("QUANTLAB_DATABASE_URL", "postgresql://nobody@/never")       # DbReviews connects only when read
    assert cli.main(["admin", "data", "check"]) == 0
    assert isinstance(seen[-1], quality.DbReviews)


# -- Values a reviewer judged wrong (the wrong_values table) --

@pytest.mark.slow
def test_a_value_judged_wrong_is_blank_in_every_read_after_the_next_update(loaded, settings):
    """The verdict lives in the database; the daily update copies it into the data version, so every DataPortal (the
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
    Guards the 2026-12-01 bug where the quarantine table overwrote the list of today's tickers, so every gap looked delisted."""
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
