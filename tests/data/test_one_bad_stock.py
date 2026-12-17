"""One bad stock never stops the daily update (#332 item 61). Past, more than once: #121, #203, #305, each costing days of
missed result files while one security's data held everything up.

The checks that can block the update are about the whole market (the calendar, SPY's price, how many stocks have a price or
a market cap, how many could not be fetched) or about the store's integrity (unique keys, known_date set). One stock's bad
data must never trip them: the bad row is dropped and the update commits (a split or a suspect value a person must judge
does stop it: test_judge_first.py).
Here each ordinary stock gets a different kind of bad answer from the fake FMP on the same day; one update must commit,
store nothing bad, and still price every other stock."""
import re
from datetime import date

import pandas as pd
import pytest
from test_judge_first import _evening
from test_pipeline import loaded as load_world

from quantlab.data.store import Store
from quantlab.data.update import update

DAY = date(2022, 5, 27)
PX = "historical-price-eod/non-split-adjusted"
ADJ = "historical-price-eod/dividend-adjusted"


def _on_day(f):
    """Apply f to the response rows, the row for DAY first. No row for DAY: unchanged."""
    def spoil(rows):
        i = next((k for k, r in enumerate(rows) if r.get("date") == DAY.isoformat()), None)
        return rows if i is None else f([rows[i], *rows[:i], *rows[i + 1:]])
    return spoil


# kind -> (endpoint, what the fake FMP answers for that stock)
SPOILS = {
    # a failed fetch: one per update here, since the fake world has 82 stocks and 2 would pass the 2% market-wide limit
    "error message": (PX, lambda rows: {"Error Message": "Limit Reach"}),
    "empty": (PX, lambda rows: []),
    "duplicate row": (PX, _on_day(lambda r: [r[0], *r])),
    "no date": (PX, _on_day(lambda r: [{**r[0], "date": None}, *r[1:]])),
    "not a trading day": (PX, _on_day(lambda r: [{**r[0], "date": "2022-05-28"}, *r])),
    "dated years ahead": (PX, _on_day(lambda r: [{**r[0], "date": "2030-01-02"}, *r])),
    "no close": (PX, _on_day(lambda r: [{k: v for k, v in r[0].items() if k != "adjClose"}, *r[1:]])),
    "null close": (PX, _on_day(lambda r: [{**r[0], "adjClose": None}, *r[1:]])),
    "negative close": (PX, _on_day(lambda r: [{**r[0], "adjClose": -5.0}, *r[1:]])),
    "text close": (PX, _on_day(lambda r: [{**r[0], "adjClose": "n/a"}, *r[1:]])),
    "adjusted: duplicate": (ADJ, _on_day(lambda r: [r[0], *r])),
    "adjusted: null": (ADJ, _on_day(lambda r: [{**r[0], "adjClose": None}, *r[1:]])),
    "adjusted: dated years ahead": (ADJ, _on_day(lambda r: [{**r[0], "date": "2030-01-02"}, *r])),
}


def _priced(store: Store, day: date) -> set[str]:
    """Tickers (FMP codes) with a price on day."""
    px = store.read("prices_daily", columns=["sid"], where="date = ?", params=[day])
    y = store.read("symbols", where="start_date <= ? and (end_date is null or end_date >= ?)", params=[day, day])
    return set(y[y["sid"].isin(px["sid"])]["symbol_fmp"])


@pytest.mark.slow
def test_one_bad_stock_never_stops_the_update(store, tmp_path, settings):
    got, fake = load_world(store, tmp_path, settings, date(2022, 5, 26), first=date(2021, 1, 4))
    tracked = _priced(store, DAY) & _priced(got, date(2022, 5, 26))   # served today by a clean FMP and already in the store
    ordinary = sorted(t for t in tracked if re.fullmatch(r"C\d+", t))
    victim = dict(zip(SPOILS, ordinary, strict=False))  # kind -> the ticker that gets it
    assert len(victim) == len(SPOILS)
    by_symbol = {t: kind for kind, t in victim.items()}
    for endpoint in {e for e, _ in SPOILS.values()}:
        def spoil(q, out, endpoint=endpoint):
            kind = by_symbol.get(q.get("symbol"))
            if kind is None or SPOILS[kind][0] != endpoint or not isinstance(out, list):
                return out
            return SPOILS[kind][1](out)
        fake.spoil[endpoint] = spoil

    fake.today = DAY
    report = update(got, DAY, settings, source=fake.provider(), now=_evening(DAY), log=lambda m: None)
    s = Store(got.root, report.version)
    assert report.version != got.version, "the update did not commit"

    px = s.read("prices_daily", where="date >= ?", params=[DAY])
    assert px["date"].max() == pd.Timestamp(DAY), "a row dated after the update day was stored"
    assert (px["close"] > 0).all() and px["close"].notna().all()
    assert not px.duplicated(["sid", "date"]).any()
    have = _priced(s, DAY)
    assert tracked - set(victim.values()) <= have, "stocks with good data lost their price for the day"
    kept = {"duplicate row", "not a trading day", "dated years ahead",          # the day's own row was fine: kept
            "adjusted: duplicate", "adjusted: null", "adjusted: dated years ahead"}
    for kind, t in victim.items():
        assert (t in have) == (kind in kept), f"{kind}: {t} {'lost' if kind in kept else 'kept'} its price for the day"
    cap = s.read("market_cap", where="date >= ?", params=[DAY])
    assert cap["date"].max() == pd.Timestamp(DAY) and (cap["market_cap"] > 0).all()
