"""Settling suspects without a person (quantlab/data/settle.py, 2026-12-15): the whole history is swept once, then each
update goes on from the last day swept; what nobody can confirm is recorded as left out and reaches the data."""
from datetime import date

import pandas as pd

from quantlab.data import notes, second_opinion, settle
from quantlab.data.quality import FileReviews, read_reviews, set_many
from quantlab.data.second_opinion import Decision
from quantlab.data.store import Store
from quantlab.testing.fixtures import FakeYahoo


def test_set_many_writes_once_and_a_day_judged_again_is_overwritten(settings):
    d = date(2026, 11, 19)
    assert set_many(settings, [("cap", 1, [d], "wrong", "unjudged", "x"), ("price", 2, [d], "real", "yahoo", "y")]) == 2
    set_many(settings, [("cap", 1, [d], "real", "allen", "checked")])
    t = read_reviews(settings)
    assert t[["kind", "sid", "verdict", "set_by"]].values.tolist() == [["cap", 1, "real", "allen"],
                                                                         ["price", 2, "real", "yahoo"]]


def test_a_split_nobody_confirms_is_recorded_as_its_stock_set_aside(settings):
    d = date(2026, 11, 19)
    decided = [Decision("split", 7, None, d, d, "wrong", "nobody could confirm it", second_opinion.UNJUDGED),
               Decision("cap", 8, "AAA", d, d, "wrong", "far off", second_opinion.BY)]
    reviews = settle.record(settings, FileReviews(settings), decided)
    assert reviews.verdicts("stock")["sid"].tolist() == [7] and reviews.verdicts("split").empty
    assert settle.count(decided) == settle.Settled(wrong=1, set_aside=1)
    assert settle.unjudged(settings)["sid"].tolist() == [7]


def _fake_cap(store: Store) -> tuple[int, pd.Timestamp]:
    """One market cap made 100x too big, as FMP's share count sometimes is."""
    caps = store.read("market_cap")
    row = caps[caps["date"] == caps["date"].max()].sort_values("market_cap").iloc[[-1]]
    txn = store.begin("a fake cap")
    txn.append("market_cap", row.assign(market_cap=row["market_cap"] * 100))
    txn.commit()
    return int(row["sid"].iloc[0]), pd.Timestamp(row["date"].iloc[0])


def test_sweep_settles_the_history_once_and_commit_puts_it_in_the_data(fresh_store, settings, monkeypatch):
    monkeypatch.setattr(second_opinion, "source", lambda: FakeYahoo())         # Yahoo knows nobody: all left out
    sid, day = _fake_cap(fresh_store)
    store = Store(fresh_store.root)
    items = settle.items_between(store, FileReviews(settings), None, date(2100, 1, 1))
    assert (sid, f"{day:%Y-%m-%d}") in {(i["sid"], i["day"]) for i in items if i["kind"] == "cap"}
    reviews, done = settle.sweep(settings, store, FileReviews(settings), log=lambda m: None)
    assert done.total == len(items) and done.unjudged + done.set_aside == done.total
    assert notes.read_json(settings, settle.SWEPT)["through"]
    assert settle.sweep(settings, store, reviews, log=lambda m: None)[1].total == 0     # swept: nothing new
    wrong = Store(store.root, settle.commit(store, reviews)).read("wrong_values")
    assert ((wrong["sid"] == sid) & (pd.to_datetime(wrong["date"]) == day) & (wrong["kind"] == "cap")).any()


def test_a_sweep_yahoo_refuses_is_asked_again_next_time(fresh_store, settings, monkeypatch):
    class Refusing(FakeYahoo):
        def shares(self, symbol):
            raise second_opinion.Busy("Too Many Requests")

    monkeypatch.setattr(second_opinion, "PAUSES", (0,))
    monkeypatch.setattr(second_opinion, "source", lambda: Refusing())
    sid, day = _fake_cap(fresh_store)
    store = Store(fresh_store.root)
    reviews, _ = settle.sweep(settings, store, FileReviews(settings), log=lambda m: None)
    assert notes.read_json(settings, settle.SWEPT) is None                      # not marked: the next one asks again
    assert not ((reviews.verdicts("cap")["sid"] == sid) & (pd.to_datetime(reviews.verdicts("cap")["date"]) == day)).any()
    monkeypatch.setattr(second_opinion, "source", lambda: FakeYahoo())          # Yahoo answers again (knows nobody)
    reviews, done = settle.sweep(settings, store, reviews, log=lambda m: None)
    assert notes.read_json(settings, settle.SWEPT)["through"] and done.total
