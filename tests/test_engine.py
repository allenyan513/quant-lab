"""The engine's accounting, one rule at a time, on a tiny made-up market.

Three companies, eight sessions across a month end. Every expected number
is worked out by hand from the prices below.
"""

import numpy as np
import pandas as pd
import pytest

from qf import Data, DataStore
from qf.sim.costs import NoCosts, SizeTier
from qf.sim.engine import simulate
from qf.strategy import Schedule, Strategy

DAYS = pd.bdate_range("2024-01-25", "2024-02-05")          # 8 sessions; Jan 31 = month end
RET = {"A": [0, .10, -.05, .02, .01, 0, .03, -.01],
       "B": [0, -.02, .04, .00, -.03, .05, .01, .02],
       "C": [0, .01, .01, .01, .01, .01, .01, .01]}
OPEN_GAP = 0.02                                              # each day: +2% overnight in A, rest intraday


def world(tmp_path, delist=None) -> Data:
    rows = []
    for sid, rs in RET.items():
        close = 100 * np.cumprod(1 + np.array(rs))
        for i, d in enumerate(DAYS):
            r = rs[i] if i else np.nan
            prev = close[i - 1] if i else close[i]
            opn = prev * (1 + OPEN_GAP) if sid == "A" and i else prev
            rows.append({"sid": sid, "date": d, "ticker": sid, "adj_open": opn, "adj_high": close[i],
                         "adj_low": close[i], "adj_close": close[i], "volume": 1e6, "ret": r})
    prices = pd.DataFrame(rows)
    month = pd.DataFrame({"sid": list(RET), "month": pd.Period("2024-01", "M"),
                          "month_end": pd.Timestamp("2024-01-31"), "eligible": True,
                          "mcap": [50e9, 5e9, 100e6], "sector": "Tech"})
    dl = pd.DataFrame(delist or [], columns=["sid", "ticker", "month", "last_trade", "kind", "delist_return"])
    return Data(DataStore(tmp_path), engine=True, tables={
        "calendar": pd.DataFrame({"date": DAYS}), "prices_daily": prices, "monthly": month, "delistings": dl})


class Fixed(Strategy):
    """Holds fixed weights, decided once at the January month end."""
    name = "fixed"
    schedule = Schedule.month_end()
    params = {"weights": {}}

    def decide(self, ctx):
        self.seen_portfolio = ctx.portfolio.copy()
        return pd.Series(self.params["weights"], dtype=float)


def nav_after(res, day) -> float:
    return float(res.daily.loc[pd.Timestamp(day), "nav"])


def test_buy_and_hold_follows_the_price(tmp_path):
    res = simulate(Fixed(weights={"A": 1.0}), world(tmp_path), "2024-01-01", "2024-01-31",
                   costs=NoCosts(), fill="same_close")
    # bought at Jan 31's close, held through Feb 5 (the next month end is past the data)
    expected = np.prod([1 + r for r in RET["A"][5:]])
    assert nav_after(res, DAYS[-1]) == pytest.approx(expected)


def test_weights_drift_with_returns(tmp_path):
    res = simulate(Fixed(weights={"A": .5, "B": .5}), world(tmp_path), "2024-01-01", "2024-01-31",
                   costs=NoCosts(), fill="same_close")
    a, b = (np.prod([1 + r for r in RET[s][5:]]) for s in "AB")
    assert nav_after(res, DAYS[-1]) == pytest.approx(0.5 * a + 0.5 * b)   # buy and hold, not daily rebalanced


def test_costs_by_size(tmp_path):
    w = {"A": .5, "B": .25, "C": .25}
    res = simulate(Fixed(weights=w), world(tmp_path), "2024-01-01", "2024-01-31",
                   costs=SizeTier(), fill="same_close")
    cost = .5 * .0005 + .25 * .0015 + .25 * .0150              # $50B, $5B, $100M (micro) tiers
    assert res.daily.loc["2024-01-31", "cost"] == pytest.approx(cost)
    assert nav_after(res, "2024-01-31") == pytest.approx(1 - cost)
    assert res.daily.loc["2024-01-31", "turnover"] == pytest.approx(0.5)  # from cash: one way, half of |change|


def test_forced_delisting_loses_30_percent_then_cash(tmp_path):
    delist = [{"sid": "A", "ticker": "A", "month": pd.Period("2024-02", "M"),
               "last_trade": pd.Timestamp("2024-02-01"), "kind": "forced", "delist_return": -0.30}]
    res = simulate(Fixed(weights={"A": .5, "C": .5}), world(tmp_path, delist), "2024-01-01", "2024-01-31",
                   costs=NoCosts(), fill="same_close")
    feb1 = 0.5 * (1 + RET["A"][5]) * 0.7 + 0.5 * (1 + RET["C"][5])
    assert nav_after(res, "2024-02-01") == pytest.approx(feb1)
    assert res.daily.loc["2024-02-01", "holdings"] == 1
    a_cash = 0.5 * (1 + RET["A"][5]) * 0.7
    later = a_cash + 0.5 * np.prod([1 + r for r in RET["C"][5:]])        # the cash earns nothing
    assert nav_after(res, DAYS[-1]) == pytest.approx(later)


def test_next_close_trades_a_session_later(tmp_path):
    res = simulate(Fixed(weights={"A": 1.0}), world(tmp_path), "2024-01-01", "2024-01-31",
                   costs=NoCosts(), fill="next_close")
    assert nav_after(res, "2024-02-01") == pytest.approx(1.0)              # still cash on Feb 1
    assert nav_after(res, DAYS[-1]) == pytest.approx(np.prod([1 + r for r in RET["A"][6:]]))


def test_next_open_gives_the_night_to_the_old_holdings(tmp_path):
    res = simulate(Fixed(weights={"A": 1.0}), world(tmp_path), "2024-01-01", "2024-01-31",
                   costs=NoCosts(), fill="next_open")
    # From cash: Feb 1's overnight +2% is missed, the intraday part is earned.
    intraday = (1 + RET["A"][5]) / (1 + OPEN_GAP)
    assert nav_after(res, "2024-02-01") == pytest.approx(intraday)


def test_strategy_sees_its_own_holdings(tmp_path):
    s = Fixed(weights={"A": 1.0})
    simulate(s, world(tmp_path), "2024-01-01", "2024-01-31", costs=NoCosts(), fill="same_close")
    assert s.seen_portfolio.empty                                           # the first decision starts from cash


def test_simulate_needs_engine_data(tmp_path):
    d = world(tmp_path)
    d.engine = False
    with pytest.raises(ValueError):
        simulate(Fixed(weights={"A": 1.0}), d, "2024-01-01", "2024-01-31")
