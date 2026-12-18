"""Suspect values left out by default (quantlab/data/settle.py, 2026-12-15): the whole history is swept once, then each
update goes on from the last day swept; every suspect is recorded as unjudged and reaches the data."""
from datetime import date

import pandas as pd
import pytest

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


# -- Suspect dividends (2026-12-18: FMP has WHLR paying $340 a share on an $11 stock) --

def _bad_dividend(store: Store, times: float = 30.0) -> tuple[Store, int, pd.Timestamp, float]:
    """The fake dividend payer's last dividend made `times` the close of the trading day before it (WHLR's was 30x)."""
    from quantlab.testing import cases as K
    divs = store.read("dividends", where="sid = ?", params=[K.DIVIDEND_PAYER])
    row = divs.sort_values("ex_date").iloc[[-1]]
    day = pd.Timestamp(row["ex_date"].iloc[0])
    prev = store.read("prices_daily", ["date", "close"], "sid = ? and date < ? order by date",
                      [K.DIVIDEND_PAYER, day.date()]).iloc[-1]
    amount = float(prev["close"]) * times
    txn = store.begin("a bad dividend")
    txn.append("dividends", row.assign(amount=amount))
    return Store(store.root, txn.commit()), K.DIVIDEND_PAYER, day, amount


def test_a_dividend_at_or_above_the_close_before_it_is_flagged(fresh_store):
    from quantlab.data import quality
    s, sid, day, amount = _bad_dividend(fresh_store)
    flagged = quality.flags(s, "dividend")
    assert flagged[["sid", "date", "value"]].values.tolist() == [[sid, day, amount]]      # every other dividend is small
    assert "30.0x the close" in flagged["reason"].iloc[0]


def test_a_large_dividend_below_the_close_is_not_flagged(fresh_store):
    """90% of the price: a spin-off or a liquidation can be real (MO 2008, Philip Morris)."""
    from quantlab.data import quality
    s, *_ = _bad_dividend(fresh_store, times=0.9)
    assert quality.flags(s, "dividend").empty


def test_a_dividend_with_a_reverse_split_that_day_is_compared_in_new_shares(fresh_store):
    """A 1-for-10 on the ex-date: the dividend may be per new share, worth 10x the old close."""
    from quantlab.data import quality
    s, sid, day, _ = _bad_dividend(fresh_store, times=3.0)
    txn = s.begin("a reverse split")
    txn.append("splits", pd.DataFrame({"sid": [sid], "date": [day], "ratio": [0.1], "known_date": [day]}))
    assert quality.flags(Store(s.root, txn.commit()), "dividend").empty


def test_a_suspect_dividend_is_left_out_of_every_read_until_judged_real(fresh_store, settings):
    """The sweep leaves it out (unjudged); once in the data (wrong_values) DataPortal doesn't return it: not in
    table("dividends"), not in rows_on (the broker's read, so it is not paid), not in the total-return adjustment. A
    person's "real" puts it back."""
    from quantlab.data.portal import DataPortal
    s, sid, day, _ = _bad_dividend(fresh_store, times=1.0)            # exactly the close: flagged
    reviews, done = settle.sweep(settings, s, FileReviews(settings), log=lambda m: None)
    assert done.left_out == 1
    assert reviews.verdicts("dividend")[["sid", "date", "verdict"]].values.tolist() == [[sid, day, "wrong"]]
    s = Store(s.root, settle.commit(s, reviews))
    assert s.read("wrong_values")[["kind", "sid"]].values.tolist() == [["dividend", sid]]

    def seen(store):
        p = DataPortal(store)
        table = p.table("dividends", ["amount"], "sid = ? and ex_date = ?", [sid, day.date()])
        return len(table), len(p.rows_on("dividends", day.date(), [sid], ["sid", "amount"]))

    assert seen(s) == (0, 0)
    assert len(DataPortal(s).table("dividends", None, "sid = ?", [sid])) > 0          # the others are still there
    set_many(settings, [("dividend", sid, [day.date()], "real", "allen", "source: the 8-K")])
    s = Store(s.root, settle.commit(s, FileReviews(settings)))
    assert s.read("wrong_values").empty and seen(s) == (1, 1)


def test_data_swept_before_the_dividend_check_has_its_dividends_swept_once(fresh_store, settings):
    """swept.json from before 2026-12-18 has no "dividends": the next sweep looks at the dividends' whole history."""
    s, sid, _, _ = _bad_dividend(fresh_store)
    last = s.info("prices_daily")["max_date"]
    notes.write_json(settings, settle.SWEPT, {"through": str(last)[:10]})
    reviews, done = settle.sweep(settings, s, FileReviews(settings), log=lambda m: None)
    assert done.left_out == 1 and (reviews.verdicts("dividend")["sid"] == sid).all()
    assert notes.read_json(settings, settle.SWEPT) == {"through": str(last)[:10], "dividends": True}
    assert settle.sweep(settings, s, reviews, log=lambda m: None)[1].total == 0       # once


def test_a_dividend_judged_wrong_has_no_part_in_total_returns(fresh_store):
    """A person judged a dividend of half the price wrong: the total-return adjustment before it no longer halves."""
    from quantlab.data.calendar import prev_session
    from quantlab.data.portal import DataPortal
    s, sid, day, _ = _bad_dividend(fresh_store, times=0.5)
    before = prev_session(day.date())

    def factor(store):
        p = DataPortal(store)
        return float(p.prices([sid], ("close",), first=before, last=before, adjust="total")["close"].iloc[0]
                     / p.prices([sid], ("close",), first=before, last=before, adjust="raw")["close"].iloc[0])

    txn = s.begin("a verdict")
    txn.write("wrong_values", pd.DataFrame({"kind": ["dividend"], "sid": [sid], "date": [day]}))
    judged = Store(s.root, txn.commit())
    assert factor(judged) / factor(s) == pytest.approx(2.0)
