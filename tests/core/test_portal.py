"""Point-in-time reads: the clock, visibility of each kind of data, price adjustment."""
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest

from quantlab.core.errors import NotVisible
from quantlab.data.portal import DataPortal
from quantlab.data.schemas import TABLES
from quantlab.testing import cases as K


def ts(d):
    return pd.Timestamp(d)


# -- the clock --

@pytest.mark.parametrize("as_of, visible", [
    (datetime(2024, 7, 2, 9, 0), date(2024, 7, 1)),          # trading day before the open: the day itself is not visible
    (datetime(2024, 7, 2, 15, 59), date(2024, 7, 1)),        # one minute before the close
    (datetime(2024, 7, 2, 16, 0), date(2024, 7, 2)),         # at the close: visible
    (date(2024, 7, 2), date(2024, 7, 1)),                    # a date only = 00:00 of that day
    (datetime(2024, 7, 3, 13, 0), date(2024, 7, 3)),         # half-day session closes at 13:00
    (datetime(2024, 7, 3, 12, 59), date(2024, 7, 2)),
    (datetime(2024, 7, 4, 12, 0), date(2024, 7, 3)),         # holiday: sees the previous trading day
    (datetime(2024, 7, 6, 12, 0), date(2024, 7, 5)),         # Saturday: sees Friday
    (date(2030, 1, 1), date(2024, 12, 31)),                  # after the data: sees the last day
    (date(2019, 1, 2), date.min),                            # before the open of the first data day: sees nothing
    (None, date(2024, 12, 31)),                              # research: everything visible
])
def test_clock(store, as_of, visible):
    assert DataPortal(store, as_of).visible_through == visible


def test_clock_converts_time_zones(store):
    assert DataPortal(store, datetime(2024, 7, 2, 20, 0, tzinfo=UTC)).visible_through == date(2024, 7, 2)    # 16:00 US Eastern
    assert DataPortal(store, datetime(2024, 7, 2, 19, 59, tzinfo=UTC)).visible_through == date(2024, 7, 1)


def test_point_in_time_property(store):
    """At random moments, every row read from every visible table satisfies known_date <= visible_through."""
    rng = np.random.default_rng(7)
    days = store.read("calendar")["date"]
    for _ in range(25):
        day = days.iloc[int(rng.integers(1, len(days)))].date()
        p = DataPortal(store, datetime(day.year, day.month, day.day, int(rng.integers(0, 24))))
        limit = ts(p.visible_through)
        for name, spec in TABLES.items():
            if not spec.visible:
                continue
            got = p.table(name)
            gate = "known_date" if "known_date" in got else "date"
            assert (got[gate] <= limit).all(), (name, day)
        assert (p.prices(fields=("close",)).index.get_level_values("date") <= limit).all()
        assert (p.statements(last=40)["known_date"] <= limit).all()
        assert (p.market_cap()["date"] <= limit).all()
        f = p.features(on=None, grid="M", only_universe=False)
        assert f.empty or (f["known_date"] <= limit).all()


def test_at_behaves_like_a_new_portal(store, portal):
    when = datetime(2022, 6, 15, 10, 0)
    a, b = portal.at(when), DataPortal(store, when)
    assert a.visible_through == b.visible_through == date(2022, 6, 14)
    pd.testing.assert_frame_equal(a.prices([K.SPLIT_4_FOR_1, K.SPY], bars=30), b.prices([K.SPLIT_4_FOR_1, K.SPY], bars=30))
    pd.testing.assert_frame_equal(a.statements([K.RESTATED]), b.statements([K.RESTATED]))
    pd.testing.assert_frame_equal(a.securities(), b.securities())
    pd.testing.assert_frame_equal(a.features(), b.features())
    assert portal.visible_through == date(2024, 12, 31)      # the original object is unaffected


def test_hidden_tables_are_refused(portal):
    with pytest.raises(NotVisible):
        portal.table("delistings")
    with pytest.raises(KeyError):
        portal.table("no such table")


# -- calendar --

def test_sessions_and_offsets(store):
    p = DataPortal(store, date(2024, 7, 9))
    assert p.sessions(date(2024, 7, 1))[-3:] == [date(2024, 7, 3), date(2024, 7, 5), date(2024, 7, 8)]
    assert p.sessions(date(2024, 7, 1), date(2024, 7, 3)) == [date(2024, 7, 1), date(2024, 7, 2), date(2024, 7, 3)]
    assert p.session_offset(date(2024, 7, 5), -1) == date(2024, 7, 3)
    assert p.session_offset(date(2024, 7, 4), -1) == date(2024, 7, 3)       # d need not be a trading day
    assert p.session_offset(date(2024, 7, 3), 1) == date(2024, 7, 5)
    assert p.session_offset(date(2024, 7, 3), 0) == date(2024, 7, 3)
    assert p.session_offset(date(2024, 12, 31), 1) == date(2025, 1, 2)      # beyond the data: use the NYSE calendar
    assert p.session_offset(date(2024, 12, 30), 3) == date(2025, 1, 3)
    assert p.session_offset(date(2025, 1, 2), -1) == date(2024, 12, 31)
    assert p.session_offset(date(2025, 1, 10), -2) == date(2025, 1, 7)      # Jan 9 was a market closure (national day of mourning)
    assert p.session_offset(date(2019, 1, 2), -1) == date(2018, 12, 31)     # before the data: also uses the NYSE calendar


# -- securities --

def test_securities_and_symbols_follow_the_clock(store):
    before, after = DataPortal(store, date(2021, 5, 28)), DataPortal(store, date(2021, 6, 2))
    assert before.symbols([K.RENAMED]).iloc[0] == K.OLD_SYMBOL and after.symbols([K.RENAMED]).iloc[0] == "NEWN"
    assert before.sids([K.OLD_SYMBOL])[K.OLD_SYMBOL] == K.RENAMED and "NEWN" not in before.sids(["NEWN"])
    assert after.sids(["NEWN"])["NEWN"] == K.RENAMED and K.OLD_SYMBOL not in after.sids([K.OLD_SYMBOL])
    assert K.IPO not in DataPortal(store, date(2023, 8, 31)).securities().index      # not listed yet: does not exist
    assert K.IPO in DataPortal(store, date(2023, 9, 5)).securities().index
    p = DataPortal(store)
    assert p.symbols([K.CLASS_B], "fmp").iloc[0] == "XYZ-B" and p.symbols([K.CLASS_B]).iloc[0] == "XYZ.B"
    assert p.sids(["XYZ.B", "SPY", "missing"]).to_dict() == {"XYZ.B": K.CLASS_B, "SPY": K.SPY}
    assert p.sids(["XYZ-B"], "fmp")["XYZ-B"] == K.CLASS_B


# -- prices and adjustment --

def test_prices_shape_and_range(portal):
    px = portal.prices([K.SPY, K.SPLIT_4_FOR_1], fields=("close", "volume"), first=date(2024, 7, 1), last=date(2024, 7, 8))
    assert px.index.names == ["sid", "date"] and list(px.columns) == ["close", "volume"]
    assert len(px) == 10 and px.index.is_monotonic_increasing
    bars = portal.prices([K.SPY], bars=60, adjust="raw")
    assert len(bars) == 60 and bars.index.get_level_values("date")[-1] == ts("2024-12-31")
    assert len(portal.prices([K.SPY], bars=1)) == 1
    assert portal.prices([999999]).empty
    with pytest.raises(ValueError):
        portal.prices([K.SPY], adjust="wrong")


def test_split_adjustment_is_continuous(portal):
    day = ts(K.SPLIT_DATE)
    raw = portal.prices([K.SPLIT_4_FOR_1], adjust="raw")["close"].droplevel("sid")
    adj = portal.prices([K.SPLIT_4_FOR_1], adjust="split")["close"].droplevel("sid")
    total = portal.prices([K.SPLIT_4_FOR_1], adjust="total")["close"].droplevel("sid")
    i = raw.index.get_loc(day)
    assert raw.iloc[i] / raw.iloc[i - 1] < 0.3                       # the raw price jumps
    assert 0.9 < adj.iloc[i] / adj.iloc[i - 1] < 1.1                 # after adjustment it is continuous
    assert adj.iloc[i - 1] == pytest.approx(raw.iloc[i - 1] / 4)     # the price before the split divided by 4
    assert adj.iloc[-1] == raw.iloc[-1]                              # the feature on the last day is 1
    pd.testing.assert_series_equal(adj, total)                       # this one pays no dividend: both adjustments are the same


def test_volume_is_adjusted_the_other_way(portal):
    raw = portal.prices([K.SPLIT_4_FOR_1], fields=("close", "volume"), adjust="raw").droplevel("sid")
    adj = portal.prices([K.SPLIT_4_FOR_1], fields=("close", "volume"), adjust="split").droplevel("sid")
    before = raw.index < ts(K.SPLIT_DATE)
    assert np.allclose(adj.loc[before, "volume"], raw.loc[before, "volume"] * 4)
    assert np.allclose(adj["close"] * adj["volume"], raw["close"] * raw["volume"])     # traded value is unaffected by the split


def test_reverse_split(portal):
    raw = portal.prices([K.REVERSE_SPLIT], adjust="raw")["close"].droplevel("sid")
    adj = portal.prices([K.REVERSE_SPLIT], adjust="split")["close"].droplevel("sid")
    before = raw.index < ts(K.REVERSE_SPLIT_DATE)
    assert np.allclose(adj[before], raw[before] * 10) and np.allclose(adj[~before], raw[~before])


def test_adjustment_uses_only_corporate_actions_known_at_the_time(store, portal):
    """Move the clock to before the split: the price then is the raw price, unaffected by a split that happened later."""
    early = DataPortal(store, date(2022, 5, 2))
    raw = early.prices([K.SPLIT_4_FOR_1], adjust="raw")["close"]
    pd.testing.assert_series_equal(early.prices([K.SPLIT_4_FOR_1], adjust="split")["close"], raw)
    pd.testing.assert_series_equal(early.prices([K.SPLIT_4_FOR_1], adjust="total")["close"], raw)
    late = portal.prices([K.SPLIT_4_FOR_1], last=date(2022, 4, 29), adjust="split")["close"]
    assert np.allclose(late, raw / 4)                                # looking at the same stretch now: divided by 4


def test_dividend_adjustment_gives_total_return(portal, store):
    d = store.read("dividends", where="sid = ? order by ex_date", params=[K.DIVIDEND_PAYER]).iloc[5]
    raw = portal.prices([K.DIVIDEND_PAYER], adjust="raw")["close"].droplevel("sid")
    total = portal.prices([K.DIVIDEND_PAYER], adjust="total")["close"].droplevel("sid")
    split = portal.prices([K.DIVIDEND_PAYER], adjust="split")["close"].droplevel("sid")
    i = raw.index.get_loc(d["ex_date"])
    prev = raw.iloc[i - 1]
    assert total.iloc[i] / total.iloc[i - 1] == pytest.approx(raw.iloc[i] / (prev - d["amount"]))   # ex-dividend day: total return
    assert total.iloc[i + 1] / total.iloc[i] == pytest.approx(raw.iloc[i + 1] / raw.iloc[i])        # other days: the same
    pd.testing.assert_series_equal(split, raw)                       # adjusting only splits: dividends do not move the price
    assert total.iloc[0] < raw.iloc[0] and total.iloc[-1] == raw.iloc[-1]


def test_dividend_adjustment_follows_the_clock(store):
    d = store.read("dividends", where="sid = ? order by ex_date", params=[K.SPY])
    cut = d["ex_date"].iloc[10]
    p = DataPortal(store, cut.date())                                # before the open on the ex-dividend day: this dividend is not visible yet
    total = p.prices([K.SPY], adjust="total")["close"].droplevel("sid")
    raw = p.prices([K.SPY], adjust="raw")["close"].droplevel("sid")
    assert total.iloc[-1] == raw.iloc[-1]
    earlier = d["ex_date"].iloc[9]
    i = raw.index.get_loc(earlier)
    assert total.iloc[i - 1] < raw.iloc[i - 1] and total.iloc[i] == pytest.approx(raw.iloc[i])


class _Wrong:
    """Review verdicts: these (sid, day) prices judged wrong."""

    def __init__(self, rows):
        self.rows = pd.DataFrame({"sid": [s for s, _ in rows], "date": [ts(d) for _, d in rows], "verdict": "wrong"})

    def verdicts(self, kind):
        return self.rows if kind == "price" else self.rows.iloc[:0]


def test_one_day_reads_give_the_same_rows_as_the_queries(store):
    """prices_on / rows_on (the broker's reads, from a year kept in memory) against prices / table, at the close, before
    the open, on a split and an ex-dividend day, across a year end, with a verdict blanking a price."""
    sids = [K.SPY, K.SPLIT_4_FOR_1, K.DIVIDEND_PAYER, K.DELISTED, 999999]
    ex = store.read("dividends", where="sid = ? order by ex_date", params=[K.DIVIDEND_PAYER])["ex_date"].iloc[5].date()
    base = DataPortal(store, reviews=_Wrong([(K.SPY, date(2022, 6, 2))]))
    for day in (K.SPLIT_DATE, date(2022, 6, 2), ex, date(2022, 12, 30), date(2023, 1, 3), date(2023, 7, 3)):
        for p in (base.at(datetime(day.year, day.month, day.day, 16, 0)), base.at(day)):   # at the close; before the open
            for fields in (("close",), ("open",), ("open", "close", "volume")):
                pd.testing.assert_frame_equal(p.prices_on(sids, day, fields),
                                              p.prices(sids, fields, first=day, last=day, adjust="raw"))
            for name, col, columns in (("splits", "date", ["sid", "ratio"]), ("dividends", "ex_date", ["sid", "amount"])):
                want = p.table(name, columns, f"{col} = ? and sid in (select unnest(?::integer[]))", [day, sids])
                pd.testing.assert_frame_equal(p.rows_on(name, day, sids, columns), want.reset_index(drop=True))
    p = base.at(datetime(2022, 6, 2, 16, 0))
    assert np.isnan(p.prices_on([K.SPY], date(2022, 6, 2))["close"].iloc[0])            # the verdict blanks it
    assert len(p.rows_on("splits", K.SPLIT_DATE, [K.SPLIT_4_FOR_1], ["ratio"])) == 1
    assert p.prices_on([], date(2022, 6, 2)).empty
    with pytest.raises(NotVisible):
        p.rows_on("delistings", date(2022, 6, 2), [K.DELISTED], ["sid"])


@pytest.mark.slow   # ~27 s (about 10,000 reference queries): runs in the release CI; the targeted test above runs in every check.sh
def test_one_day_reads_match_the_queries_on_every_day_for_every_security(store):
    """The broker's reads (prices_on / rows_on) keep their own copy of the point-in-time cut; a rule changed in prices() or
    table() and not there would let the broker fill on other data than the algorithm sees, silently. So: every trading
    day of the fake data, every security, at the close and before the open, walking forward like a backtest (years are
    dropped as it goes), with verdicts blanking a few prices. Any difference fails here."""
    sids = sorted(int(s) for s in store.read("securities", ["sid"])["sid"]) + [999999]
    days = DataPortal(store).sessions()
    rng = np.random.default_rng(0)
    wrong = [(int(rng.choice(sids[:-1])), days[int(i)]) for i in rng.integers(0, len(days), 40)]
    base = DataPortal(store, reviews=_Wrong(wrong))
    fields = ("open", "high", "low", "close", "volume")
    actions = {name: (TABLES[name].date_col, list(TABLES[name].columns)) for name in ("splits", "dividends")}
    for day in days:
        for p in (base.at(datetime(day.year, day.month, day.day, 16, 0)), base.at(day)):   # at the close; before the open
            for asked in (day, p.session_offset(day, -1)):                                 # the day, and the previous close
                pd.testing.assert_frame_equal(p.prices_on(sids, asked, fields),
                                              p.prices(sids, fields, first=asked, last=asked, adjust="raw"), obj=f"{asked}")
            for name, (col, columns) in actions.items():
                want = p.table(name, columns, f"{col} = ? and sid in (select unnest(?::integer[]))", [day, sids])
                pd.testing.assert_frame_equal(p.rows_on(name, day, sids, columns), want.reset_index(drop=True),
                                              obj=f"{name} {day}")
    assert any(base.at(datetime(d.year, d.month, d.day, 16, 0)).prices_on([s], d)["close"].isna().all() for s, d in wrong)


def test_one_day_reads_query_once_per_year(store, monkeypatch):
    """A year of trading days costs one read per table (plus one when a new security is asked for), not one per day."""
    calls = []
    real = type(store).read
    monkeypatch.setattr(type(store), "read", lambda self, *a, **kw: calls.append(a[0]) or real(self, *a, **kw))
    base = DataPortal(store)
    calls.clear()
    for day in base.sessions(date(2023, 1, 1), date(2023, 12, 31)):
        p = base.at(datetime(day.year, day.month, day.day, 16, 0))
        p.prices_on([K.SPY], day, ("open", "close"))
        p.rows_on("splits", day, [K.SPY], ["ratio"])
        p.rows_on("dividends", day, [K.SPY], ["amount"])
    p.prices_on([K.SPY, K.DIVIDEND_PAYER], date(2023, 12, 29))
    assert sorted(calls) == ["dividends", "prices_daily", "prices_daily", "splits"]


def test_price_matrix(portal):
    m = portal.price_matrix("close", first=date(2024, 12, 2))
    assert m.index[0] == ts("2024-12-02") and m.index[-1] == ts("2024-12-31") and m.index.is_monotonic_increasing
    assert K.SPY in m.columns and K.DELISTED not in m.columns
    assert m[K.SPY].notna().all()


def test_market_cap(store):
    p = DataPortal(store, date(2024, 7, 9))
    cap = p.market_cap([K.SPY, K.DELISTED, K.SPLIT_4_FOR_1])
    assert list(cap.columns) == ["market_cap", "shares", "date"]
    assert cap.at[K.SPY, "date"] == ts("2024-07-08") and K.DELISTED not in cap.index      # delisted a year ago: no market cap
    assert DataPortal(store, date(2023, 7, 6)).market_cap([K.DELISTED]).at[K.DELISTED, "date"] == ts(K.DELIST_DATE)
    old = p.market_cap([K.SPY], on=date(2022, 1, 3))
    assert old.at[K.SPY, "date"] == ts("2022-01-03")
    assert len(p.market_cap()) > 70


# -- financial statements --

def test_statements_latest_periods(portal):
    q = portal.statements([K.SPLIT_4_FOR_1], last=8, columns=["revenue", "net_income"])
    assert q["q"].tolist() == list(range(8)) and q["period_end"].is_monotonic_decreasing
    assert list(q.columns) == ["sid", "period_end", "version", "fiscal_year", "fiscal_period", "known_date",
                               "accepted_at", "known_imputed", "revenue", "net_income", "q"]
    assert q["period_end"].iloc[0] == ts("2024-09-30")
    assert portal.statements([K.NO_STATEMENTS]).empty
    a = portal.statements([K.SPLIT_4_FOR_1], freq="A", last=2)
    assert a["fiscal_period"].tolist() == ["FY", "FY"] and a["period_end"].iloc[0] == ts("2023-12-31")


def test_restatement_shows_up_only_when_known(store):
    def net_income(as_of):
        q = DataPortal(store, as_of).statements([K.RESTATED], last=40, columns=["net_income"])
        row = q[q["period_end"] == ts(K.RESTATED_PERIOD)].iloc[0]
        return row["version"], row["net_income"]

    v1, first = net_income(K.RESTATED_KNOWN)                         # before the open on the restatement day: still the first version
    v2, second = net_income(date(2022, 3, 16))
    assert (v1, v2) == (1, 2) and second == pytest.approx(first * 0.8)


def test_late_filing_is_invisible_until_filed(store):
    def latest(as_of):
        return DataPortal(store, as_of).statements([K.LATE_FILER], last=1)["period_end"].iloc[0]

    assert latest(date(2023, 4, 3)) == ts("2022-09-30")              # first trading day of April: Q4 is not published yet, so it uses Q3
    assert latest(K.LATE_KNOWN) == ts("2022-09-30")                  # before the open on the day it became known it is still not visible
    assert latest(datetime(2023, 4, 6, 16, 0)) == ts(K.LATE_PERIOD)  # visible after the close


def test_other_event_tables(store):
    p = DataPortal(store, date(2022, 6, 1))
    e = p.earnings([K.SPLIT_4_FOR_1])
    assert (e["known_date"] <= ts("2022-05-31")).all() and e["announce_date"].is_monotonic_increasing and len(e) > 5
    assert len(p.earnings([K.SPLIT_4_FOR_1], first=date(2022, 1, 1))) == 2
    est = p.estimates([K.SPLIT_4_FOR_1])
    assert est["period_end"].is_unique and (est["date"] <= ts("2022-05-31")).all()
    assert p.sectors([K.SPLIT_4_FOR_1]).at[K.SPLIT_4_FOR_1, "sector"] is not None
    assert (p.ratings()["date"] <= ts("2022-05-31")).all()


# -- features table --

def test_features_of_a_day(store):
    p = DataPortal(store, date(2024, 12, 2))                         # before the open on the first trading day of December
    f = p.features(on=date(2024, 12, 2), grid="M")
    assert f.index.name == "sid" and f["in_universe"].all() and len(f) > 60
    assert (f["known_date"] == ts("2024-11-29")).all()
    everyone = p.features(on=date(2024, 12, 2), grid="M", only_universe=False)
    assert len(everyone) > len(f) and K.PENNY in everyone.index and K.PENNY not in f.index
    assert p.features(on=None, grid="M")["date"].iloc[0] == ts("2024-12-02")           # the latest visible rating day
    assert DataPortal(store, date(2024, 11, 29)).features(on=date(2024, 12, 2), grid="M").empty    # not visible yet
    assert p.features(on=date(2024, 12, 3), grid="M").empty         # that day is not in the monthly grid: empty table


def test_features_kept_for_the_year_still_hide_the_future(store):
    """features() keeps a year of the table in memory, shared by every portal from at(): a later portal filling it first
    must not let an earlier one see a rating day not known yet (2026-12-08)."""
    base = DataPortal(store)
    late = base.at(date(2024, 12, 3))
    assert len(late.features(on=date(2024, 12, 2), grid="M")) > 60          # fills the year's rows
    early = base.at(date(2024, 11, 29))                                     # 00:00: the close of 11-29 not visible yet
    assert early.features(on=date(2024, 12, 2), grid="M").empty
    assert early.features(on=None, grid="M")["date"].iloc[0] < ts("2024-12-02")


def test_features_names(portal):
    f = portal.features(["roic"], on=date(2024, 12, 2), grid="M")
    assert list(f.columns) == ["date", "grid", "symbol", "company_id", "price", "market_cap", "adv_60d",
                               "universe_rank", "in_universe", "stmt_age_days", "known_date", "roic"]
    with pytest.raises(KeyError, match="not in the features table"):
        portal.features(["no such feature"], on=date(2024, 12, 2), grid="M")


def test_features_for_tomorrow(store):
    """Data runs through 2024-12-31. Rate the next trading day (2025-01-02): move the clock to 09:00 that day and the features of that day can be read."""
    p = DataPortal(store, datetime(2025, 1, 2, 9, 0))
    assert p.visible_through == date(2024, 12, 31)
    f = p.features(on=date(2025, 1, 2), grid="D")
    assert len(f) > 60 and (f["known_date"] == ts("2024-12-31")).all()


# -- manual review --

class Reviews:
    def __init__(self, rows):
        self.rows = pd.DataFrame(rows, columns=["kind", "sid", "date", "verdict"])

    def verdicts(self, kind):
        return self.rows[self.rows["kind"] == kind][["sid", "date", "verdict"]]


def test_reviews_blank_wrong_prices_and_caps(store):
    reviews = Reviews([("price", K.SPY, date(2024, 7, 2), "wrong"), ("price", K.SPY, date(2024, 7, 3), "real"),
                       ("cap", K.SPY, date(2024, 7, 8), "wrong")])
    p = DataPortal(store, date(2024, 7, 9), reviews=reviews)
    px = p.prices([K.SPY], first=date(2024, 7, 1), last=date(2024, 7, 5), adjust="raw")["close"].droplevel("sid")
    assert pd.isna(px[ts("2024-07-02")]) and px.drop(ts("2024-07-02")).notna().all()
    assert p.market_cap([K.SPY]).at[K.SPY, "date"] == ts("2024-07-05")       # the day judged wrong is skipped, the previous day is taken
    assert DataPortal(store, date(2024, 7, 9)).market_cap([K.SPY]).at[K.SPY, "date"] == ts("2024-07-08")
    assert p.at(date(2024, 7, 9)).reviews is reviews                        # at() carries the same verdicts


# -- truncation test --

def test_truncated_store_gives_the_same_answers(store, tmp_path):
    """Cut the data at some day (keeping only rows already known at that day's close), ask the same question on that day, and the answer must equal the one from the full data.
    If anything uses data after that day (a future split, dividend, restatement, rename), this test fails."""
    from quantlab.data.store import Store
    cut = date(2022, 3, 31)                                   # afterwards there is still: a split, several dividends, a late report, a delisting, a listing
    small = Store.init(tmp_path / "cut")
    txn = small.begin("truncate")
    for name, spec in TABLES.items():
        if not store.has(name):                               # wrong_values: only there once a value is judged wrong
            continue
        gate = "known_date" if "known_date" in spec.columns else "date"
        txn.write(name, store.read(name, where=f"{gate} <= ?", params=[cut]))
    txn.commit()
    when = datetime(cut.year, cut.month, cut.day, 16, 0)
    full, part = DataPortal(store, when), DataPortal(Store(small.root))
    assert full.visible_through == part.visible_through == cut

    sids = [K.SPY, K.SPLIT_4_FOR_1, K.REVERSE_SPLIT, K.DIVIDEND_PAYER, K.RESTATED, K.RENAMED, K.DELISTED]
    for adjust in ("raw", "split", "total"):
        a = full.prices(sids, fields=("open", "close", "volume"), adjust=adjust)
        b = part.prices(sids, fields=("open", "close", "volume"), adjust=adjust)
        pd.testing.assert_frame_equal(a, b, rtol=1e-12)
    pd.testing.assert_frame_equal(full.price_matrix("close"), part.price_matrix("close"), rtol=1e-12)
    pd.testing.assert_frame_equal(full.statements(last=12), part.statements(last=12))
    pd.testing.assert_frame_equal(full.statements(freq="A", last=3), part.statements(freq="A", last=3))
    pd.testing.assert_frame_equal(full.market_cap(), part.market_cap())
    pd.testing.assert_frame_equal(full.securities(), part.securities())
    pd.testing.assert_frame_equal(full.earnings(), part.earnings())
    pd.testing.assert_frame_equal(full.estimates(), part.estimates())
    pd.testing.assert_frame_equal(full.sectors(), part.sectors())
    pd.testing.assert_frame_equal(full.table("fx_daily", order="currency, date"), part.table("fx_daily", order="currency, date"))
    pd.testing.assert_frame_equal(full.features(grid="M", only_universe=False), part.features(grid="M", only_universe=False))
    assert full.sessions() == part.sessions()
