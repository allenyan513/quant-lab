"""The daily update fetches the top FULL_RANK stocks by market cap in full and only watches the smaller ones (Allen
2026-12-15): a watched stock that grows, or whose turn comes, is fetched from its last price, so its history has no
hole."""
from datetime import date

import pandas as pd
import pytest
from test_judge_first import _run
from test_pipeline import loaded as load_world

from quantlab.data import update as update_mod
from quantlab.data.quality import MemoryReviews
from quantlab.data.update import tracked_symbols

DAY1, DAY2 = date(2022, 5, 27), date(2022, 5, 31)


@pytest.fixture
def small_top(store, tmp_path, settings, monkeypatch):
    got, fake = load_world(store, tmp_path, settings, date(2022, 5, 26), first=date(2021, 1, 4))
    monkeypatch.setattr(update_mod, "FULL_RANK", 10)            # the fake world has a few dozen: most are "small"
    monkeypatch.setattr(update_mod, "WATCH_GROUPS", 1000)       # no turn comes in these two days
    return got, fake


def _days(store, sid):
    return [d.date() for d in store.read("prices_daily", ["date"], "sid = ? and date >= ?", [sid, date(2022, 5, 20)])["date"]]


@pytest.mark.slow
def test_small_stocks_are_watched_and_one_that_grows_is_filled_in(small_top, settings):
    got, fake = small_top
    symbols = tracked_symbols(got.read("securities"), got.read("symbols"))
    caps = got.read("market_cap", ["sid", "market_cap"], "date = ?", [date(2022, 5, 26)])
    etfs = set(got.read("securities", where="security_type = 'etf'")["sid"])
    small = caps[~caps["sid"].isin(etfs)].sort_values("market_cap")["sid"].tolist()[:3]
    report, s1 = _run(got, fake, DAY1, settings)
    priced = set(s1.read("prices_daily", ["sid"], "date = ?", [DAY1])["sid"])
    assert not priced & set(small)                               # watched, not fetched
    assert len(priced) < len(symbols)
    assert any(e == "batch-quote" for e, _ in fake.calls)
    coverage = next(c for c in report.checks if c.name == "prices.coverage")
    assert coverage.ok and "securities fetched" in coverage.detail

    grower = small[0]                                            # the quote says it is suddenly large
    code = next(c for c, sid in symbols.items() if sid == grower)
    fake.spoil["batch-quote"] = lambda q, out: [{**x, "marketCap": 1e15} if x["symbol"] == code else x for x in out]
    _, s2 = _run(s1, fake, DAY2, settings)
    world = [d.date() for d in fake.px.loc[(fake.px["sid"] == fake._sid(code))
                                            & (fake.px["date"] >= pd.Timestamp(2022, 5, 20))
                                            & (fake.px["date"] <= pd.Timestamp(DAY2)), "date"]]
    assert _days(s2, grower) == sorted(world)                    # DAY1, missed while watched, is filled in
    assert DAY2 not in _days(s2, small[1])                       # still watched


@pytest.mark.slow
def test_a_security_marked_not_a_stock_is_no_longer_tracked(small_top, settings, monkeypatch):
    got, fake = small_top
    monkeypatch.setattr(update_mod, "FULL_RANK", 10_000)                     # everyone in full: only the mark matters
    caps = got.read("market_cap", ["sid", "market_cap"], "date = ?", [date(2022, 5, 26)])
    common = set(got.read("securities", where="security_type = 'common'")["sid"])
    sid = int(caps[caps["sid"].isin(common)].sort_values("market_cap").iloc[-1]["sid"])
    reviews = MemoryReviews()
    reviews.set("stock", sid, date(2022, 5, 26), "wrong")
    _, s1 = _run(got, fake, DAY1, settings, reviews=reviews)
    assert s1.read("securities", where="sid = ?", params=[sid])["security_type"].tolist() == ["other"]
    assert DAY1 not in _days(s1, sid)
    assert sid not in tracked_symbols(s1.read("securities"), s1.read("symbols")).values()
    reviews.set("stock", sid, date(2022, 5, 27), "real")                    # a person puts it back
    _, s2 = _run(s1, fake, DAY2, settings, reviews=reviews)
    assert s2.read("securities", where="sid = ?", params=[sid])["security_type"].tolist() == ["common"]
    assert sid in tracked_symbols(s2.read("securities"), s2.read("symbols")).values()
