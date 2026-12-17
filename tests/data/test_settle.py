"""Suspect values left out by default (quantlab/data/settle.py, 2026-12-15): the whole history is swept once, then each
update goes on from the last day swept; every suspect is recorded as unjudged and reaches the data."""
from datetime import date

import pandas as pd

from quantlab.data import notes, settle
from quantlab.data.quality import FileReviews, not_stocks, read_reviews, set_many
from quantlab.data.store import Store


def test_set_many_writes_once_and_a_day_judged_again_is_overwritten(settings):
    d = date(2026, 11, 19)
    assert set_many(settings, [("cap", 1, [d], "wrong", "unjudged", "x"), ("price", 2, [d], "real", "allen", "y")]) == 2
    set_many(settings, [("cap", 1, [d], "real", "allen", "checked")])
    t = read_reviews(settings)
    assert t[["kind", "sid", "verdict", "set_by"]].values.tolist() == [["cap", 1, "real", "allen"],
                                                                         ["price", 2, "real", "allen"]]


def test_every_suspect_is_left_out_and_a_split_only_the_split(settings):
    items = [{"kind": "cap", "sid": 8, "symbol": "AAA", "day": "2024-08-05", "last": "2024-08-06",
              "value": 3e11, "reason": "cap 100x shares x close"},
             {"kind": "split", "sid": 7, "symbol": "SPLT", "day": "2024-08-05", "ratio": 10.0, "close": 5.0,
              "prev_close": 20.0, "move": 2.5}]
    reviews, decided = settle.settle(settings, FileReviews(settings), items)
    assert settle.count(decided) == settle.Settled(left_out=1, splits=1)
    caps = reviews.verdicts("cap")
    assert caps[["sid", "verdict"]].values.tolist() == [[8, "wrong"], [8, "wrong"]]           # both days of the run
    assert not_stocks(reviews) == set()                                        # the stock stays
    assert reviews.verdicts("split")[["sid", "verdict"]].values.tolist() == [[7, "wrong"]]
    assert set(settle.unjudged(settings)["sid"]) == {7, 8}
    assert "2.50x" in settle.unjudged(settings).query("sid == 7")["note"].iloc[0]


def _fake_cap(store: Store) -> tuple[int, pd.Timestamp]:
    """One market cap made 100x too big, as FMP's share count sometimes is."""
    caps = store.read("market_cap")
    row = caps[caps["date"] == caps["date"].max()].sort_values("market_cap").iloc[[-1]]
    txn = store.begin("a fake cap")
    txn.append("market_cap", row.assign(market_cap=row["market_cap"] * 100))
    txn.commit()
    return int(row["sid"].iloc[0]), pd.Timestamp(row["date"].iloc[0])


def test_sweep_settles_the_history_once_and_commit_puts_it_in_the_data(fresh_store, settings):
    sid, day = _fake_cap(fresh_store)
    store = Store(fresh_store.root)
    items = settle.items_between(store, FileReviews(settings), None, date(2100, 1, 1))
    assert (sid, f"{day:%Y-%m-%d}") in {(i["sid"], i["day"]) for i in items if i["kind"] == "cap"}
    reviews, done = settle.sweep(settings, store, FileReviews(settings), log=lambda m: None)
    assert done.total == len(items)
    assert notes.read_json(settings, settle.SWEPT)["through"]
    assert settle.sweep(settings, store, reviews, log=lambda m: None)[1].total == 0     # swept: nothing new
    wrong = Store(store.root, settle.commit(store, reviews)).read("wrong_values")
    assert ((wrong["sid"] == sid) & (pd.to_datetime(wrong["date"]) == day) & (wrong["kind"] == "cap")).any()


def test_without_wrong_splits_leaves_out_only_those(settings):
    splits = pd.DataFrame({"sid": [7, 7, 8], "date": pd.to_datetime(["2010-07-20", "2014-01-02", "2010-07-20"]),
                           "ratio": [2.0, 3.0, 2.0]})
    set_many(settings, [("split", 7, [date(2010, 7, 20)], "wrong", "unjudged", "x")])
    kept = settle.without_wrong_splits(splits, FileReviews(settings))
    assert kept[["sid", "ratio"]].values.tolist() == [[7, 3.0], [8, 2.0]]
