"""ResearchBook: history gives the same result as in the algorithm; after set_start_date later data is not visible; universe_history."""
from datetime import date, datetime

import pandas as pd

from quantlab.engine.exports import ResearchBook, Resolution

ALGO = """
class H(Algorithm):
    def initialize(self):
        self.syms = [self.add_equity(t).symbol for t in ("SPY", "C030", "XYZ.B")]
        self.schedule.on(self.date_rules.on(2024, 6, 3), self.time_rules.at(9, 0), self.go)
    def go(self):
        h = self.history(self.syms, 30, Resolution.DAILY)
        self.object_store.save("h.csv", h.reset_index().assign(symbol=lambda d: d["symbol"].astype(str)).to_csv(index=False))
"""


def test_history_same_as_algorithm(runner, store):
    r, out = runner(ALGO, date(2024, 6, 3), date(2024, 6, 3))
    assert r.status == "completed", r.error
    from_algo = pd.read_csv(out.objects / "h.csv", parse_dates=["time"])
    qb = ResearchBook(store, as_of=datetime(2024, 6, 3, 9, 0))
    h = qb.history([qb.symbol(t) for t in ("SPY", "C030", "XYZ.B")], 30, Resolution.DAILY)
    mine = h.reset_index().assign(symbol=lambda d: d["symbol"].astype(str))
    pd.testing.assert_frame_equal(mine, from_algo, check_dtype=False)


def test_default_clock_and_set_start_date(store):
    qb = ResearchBook(store)
    spy = qb.add_equity("SPY").symbol
    assert qb.history(spy, 1).index.get_level_values("time")[-1] == pd.Timestamp("2024-12-31 16:00")
    qb.set_start_date(2021, 6, 30)
    h = qb.history(spy, datetime(2021, 1, 1), datetime(2022, 1, 1))
    assert h.index.get_level_values("time")[-1] == pd.Timestamp("2021-06-30 16:00")
    assert qb.securities[spy].price == float(h["close"].iloc[-1])
    assert qb.portal.visible_through == date(2021, 6, 30) and qb.store is store
    assert qb.time == datetime(2021, 6, 30, 23, 59)


def test_fundamentals_and_universe_history(store):
    qb = ResearchBook(store)
    qb.set_start_date(2024, 3, 1)
    f = qb.fundamentals([qb.symbol("C030")])[0]
    assert f.market_cap > 0

    def top3(fundamental):
        return [x.symbol for x in sorted(fundamental, key=lambda x: -x.market_cap if x.market_cap == x.market_cap
                                         else 0)[:3]]
    u = qb.add_universe(top3)
    got = qb.universe_history(u, date(2024, 3, 4), date(2024, 3, 6))
    assert list(got.index) == [pd.Timestamp("2024-03-04"), pd.Timestamp("2024-03-05"), pd.Timestamp("2024-03-06")]
    assert all(len(v) == 3 for v in got)
    assert qb.time == datetime(2024, 3, 1, 23, 59)                 # after the run the clock is set back to where it was


def test_features_extension(store):
    qb = ResearchBook(store, as_of=datetime(2024, 6, 3, 9, 0))
    x = qb.features(names=["roic"])
    assert len(x) > 50 and x["date"].iloc[0] == pd.Timestamp("2024-06-03") and x["in_universe"].all()
    assert x.index[0].value == x["symbol"].iloc[0]
    one = qb.features([qb.symbol("C030")], names=["roic"])
    assert [s.value for s in one.index] == ["C030"]
    assert qb.history(qb.symbol("SPY"), 5, Resolution.DAILY).shape == (5, 5)
