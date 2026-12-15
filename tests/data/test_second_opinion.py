"""The second opinion (quantlab/data/second_opinion.py): every suspect value is checked against Yahoo; what Yahoo can't
answer is left out by default, and nothing waits for a person. Yahoo here is always a fake (tests/conftest.py)."""
import sys
import types
from datetime import date

import pandas as pd
import pytest
from test_judge_first import _run, _sid, loaded  # noqa: F401  (loaded is a fixture)

from quantlab.data import second_opinion as O
from quantlab.data.quality import CheckResult, MemoryReviews, not_stocks
from quantlab.testing import cases as K
from quantlab.testing.fixtures import FakeYahoo


def test_verdicts():
    assert O.cap_verdict(203e9, 0.04e9)[0] == "wrong"           # RTB, 2026-07: a small company shown at $203B
    assert O.cap_verdict(133e9, 129.5e9)[0] == "real"           # IBKR, every class counted on both sides
    assert O.cap_verdict(2132e9, 1020e9)[0] == "wrong"          # BRK.B 2026-12-07: FMP twice the company
    assert O.cap_verdict(1e9, 1.6e9)[0] == "wrong"              # off the other way too
    assert O.price_verdict(1.00, 12.5)[0] == "wrong" and O.price_verdict(12.4, 12.5)[0] == "real"
    splits = pd.Series([0.0167, 0.05], index=pd.to_datetime(["2026-07-06", "2026-11-20"]))
    assert O.split_verdict(splits, date(2026, 7, 6), 1 / 60)[0] == "real"
    assert O.split_verdict(splits, date(2026, 11, 19), 0.05)[0] == "real"      # Yahoo dates it a day later
    assert O.split_verdict(splits, date(2026, 11, 19), 0.1)[0] == "wrong"      # another ratio
    assert O.split_verdict(splits, date(2026, 3, 2), 0.1)[0] == "wrong"        # no split there


def _check(name, *items):
    return CheckResult(name, "block", False, "x", tuple(items))


def test_settle_answers_what_yahoo_knows_and_leaves_the_rest():
    yahoo = FakeYahoo(shares={"BIG": 1e9, "TINY": 2e6, "REV": 5e6},
                      splits={"REV": {"2026-03-02": 0.1}},
                      closes={"BIG": {"2026-02-27": 12.5}})
    closes = {(1, date(2026, 2, 27)): 10.0, (2, date(2026, 2, 27)): 3.0, (3, date(2026, 2, 27)): 4.0}
    checks = [
        _check("caps.suspects",
               {"kind": "cap", "sid": 2, "symbol": "TINY", "day": "2026-02-27", "last": "2026-03-04", "value": 60e9},
               {"kind": "cap", "sid": 1, "symbol": "BIG", "day": "2026-02-27", "last": "2026-02-27", "value": 11e9},
               # 1-for-10 after the day: Yahoo's 5M shares were 50M then, x $4 = $200M, as FMP says
               {"kind": "cap", "sid": 3, "symbol": "REV", "day": "2026-02-27", "last": "2026-02-27", "value": 0.2e9},
               {"kind": "cap", "sid": 4, "symbol": "GONE", "day": "2026-02-27", "last": "2026-02-27", "value": 5e9}),
        _check("prices.suspects",
               {"kind": "price", "sid": 1, "symbol": "BIG", "day": "2026-02-27", "last": "2026-02-27", "value": 10.0}),
        _check("splits.consistent", {"kind": "split", "sid": 3, "symbol": "REV", "day": "2026-03-02", "ratio": 0.1}),
        CheckResult("prices.coverage", "block", False, "not for a second opinion"),
    ]
    got = {(d.kind, d.symbol): d for d in O.settle(checks, lambda sid, day: closes.get((sid, day)), yahoo)}
    assert {k: d.verdict for k, d in got.items()} == {
        ("cap", "TINY"): "wrong", ("cap", "BIG"): "real", ("cap", "REV"): "real",
        ("price", "BIG"): "wrong",                             # 10.0 against Yahoo's 12.5
        ("split", "REV"): "real"}
    assert got[("cap", "TINY")].last == date(2026, 3, 4)       # the whole run, judged on its first day
    assert yahoo.asked.count("BIG") == 1                       # one question per symbol


def test_a_past_day_uses_the_share_count_of_then():
    """Yahoo's history tracks the traded class as reported then: 100 in 2018, 200 in 2024 (after a 2-for-1 in 2020).
    Every class now is 400, twice the traded one. On 2018-03-01 every class was then 100 x 2 = 200 shares."""
    splits = pd.Series([2.0], index=pd.to_datetime(["2020-06-01"]))
    history = pd.Series([100.0, 200.0], index=pd.to_datetime(["2018-02-15", "2024-01-10"]))
    assert O.shares_on(date(2018, 3, 1), 400.0, splits, history) == pytest.approx(200.0)
    assert O.shares_on(date(2025, 3, 1), 400.0, splits, history) == pytest.approx(400.0)    # after the last point: now
    assert O.shares_on(date(2012, 3, 1), 400.0, splits, history) is None                   # no count near the day
    assert O.shares_on(date(2018, 3, 1), 400.0, splits, None) == pytest.approx(200.0)      # no history: now, split back


def test_decide_all_leaves_out_what_nobody_can_confirm():
    yahoo = FakeYahoo(shares={"AAA": 1e9}, splits={"AAA": {}})
    items = [{"kind": "cap", "sid": 1, "symbol": "AAA", "day": "2026-11-19", "value": 1e10},       # 1e9 x 10: real
             {"kind": "cap", "sid": 2, "symbol": "ZZZ", "day": "2026-11-19", "value": 1e10},       # unknown to Yahoo
             {"kind": "split", "sid": 3, "symbol": None, "day": "2026-11-19", "ratio": 2.0}]       # no symbol
    got = {d.sid: (d.verdict, d.by) for d in O.decide_all(items, lambda *a: 10.0, yahoo)}
    assert got == {1: ("real", O.BY), 2: ("wrong", O.UNJUDGED), 3: ("wrong", O.UNJUDGED)}


def test_yahoo_failing_means_no_answer(monkeypatch):
    class Broken:
        def __init__(self, symbol):
            self.symbol = symbol

        @property
        def info(self):
            raise ValueError("no data for this symbol")

    seen = []
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=lambda s: seen.append(s) or Broken(s)))
    assert O.Yahoo().shares("BRK.A") is None and seen == ["BRK-A"]
    assert O.settle([_check("caps.suspects", {"kind": "cap", "sid": 1, "symbol": "BRK.A", "day": "2026-11-19",
                                              "value": 3.6e15})], lambda *a: 1.0, O.Yahoo()) == []


def test_too_many_requests_is_not_an_answer(monkeypatch):
    """Yahoo's rate limit (or no connection) is no verdict: everyone pauses and asks again; after the last pause the
    items get no decision with busy="later" (the sweep asks them next time), and are left out with the default."""
    class Limited:
        def __init__(self, symbol):
            pass

        @property
        def info(self):
            raise RuntimeError("Too Many Requests. Rate limited. Try after a while.")

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=Limited))
    monkeypatch.setattr(O, "PAUSES", (0, 0))
    item = {"kind": "cap", "sid": 1, "symbol": "AAA", "day": "2026-11-19", "value": 1e10}
    assert O.answer([item], lambda *a: 1.0, O.Yahoo()) == ([], {"AAA"})
    assert O.decide_all([item], lambda *a: 1.0, O.Yahoo(), busy="later") == []
    [left] = O.decide_all([item], lambda *a: 1.0, O.Yahoo())
    assert (left.verdict, left.by) == ("wrong", O.UNJUDGED) and "too many requests" in left.why


# -- End to end: fake FMP -> daily update, with the world's 4-for-1 split on 2022-06-01 recorded as 10-for-1 --

def _shares(got, sid):
    """The stock's shares after the 4-for-1, as Yahoo would have them."""
    return float(got.read("market_cap", where="sid = ?", params=[sid])["shares"].iloc[-1]) * 4


@pytest.mark.slow
def test_yahoo_confirms_the_split_and_the_update_goes_through(loaded, settings, monkeypatch):  # noqa: F811
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0
    sid = _sid(got, symbol)
    yahoo = FakeYahoo(shares={symbol: _shares(got, sid)}, splits={symbol: {"2022-06-01": 10.0}})
    monkeypatch.setattr(O, "source", lambda: yahoo)
    reviews = MemoryReviews()
    _, s = _run(got, fake, date(2022, 6, 6), settings, reviews=reviews)
    assert s.read("splits", where="sid = ?", params=[sid])["ratio"].tolist() == [10.0]
    assert reviews.verdicts("split")[["sid", "verdict"]].values.tolist() == [[sid, "real"]]


@pytest.mark.slow
def test_a_split_nobody_can_confirm_sets_the_stock_aside(loaded, settings):  # noqa: F811
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0
    sid = _sid(got, symbol)
    reviews = MemoryReviews()                                                    # Yahoo doesn't know the stock
    _, s = _run(got, fake, date(2022, 6, 6), settings, reviews=reviews)          # goes through all the same
    assert sid in not_stocks(reviews)
    assert s.read("securities", where="sid = ?", params=[sid])["security_type"].tolist() == ["other"]   # no pool has it


@pytest.mark.slow
def test_a_split_yahoo_doesnt_have_is_left_out_and_the_update_starts_over(loaded, settings, monkeypatch):  # noqa: F811
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0
    sid = _sid(got, symbol)
    yahoo = FakeYahoo(shares={symbol: _shares(got, sid)}, splits={symbol: {"2022-06-01": 4.0}})
    monkeypatch.setattr(O, "source", lambda: yahoo)
    reviews = MemoryReviews()
    _, s = _run(got, fake, date(2022, 6, 6), settings, reviews=reviews)
    assert s.read("splits", where="sid = ?", params=[sid]).empty                 # left out
    assert reviews.verdicts("split")["verdict"].tolist() == ["wrong"]
    # without the split the cap looks off next to the price; Yahoo's shares x close agree with FMP's cap: real
    caps = reviews.verdicts("cap")
    assert len(caps) and set(caps["verdict"]) == {"real"} and set(caps["sid"]) == {sid}
