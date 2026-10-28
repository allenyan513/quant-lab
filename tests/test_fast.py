"""The fast path gives the engine's numbers, session by session."""

import numpy as np
import pandas as pd
import pytest

from qf.sim.costs import Impact, NoCosts, SizeTier
from qf.sim.engine import simulate
from qf.sim.fast import simulate_fast, simulate_weights
from qf.strategy import Schedule, Strategy
from qf.strategy import construct as C
from strategies.sue_large_caps import SueLargeCaps
from test_engine import Fixed, world


class Reversal(Strategy):
    """Daily: buy last week's losers (a stress test - every session trades)."""
    name = "reversal_daily"
    schedule = Schedule.daily()
    params = {"min_mcap": 300e6}

    def select(self, ctx):
        return ctx.universe(min_mcap=self.params["min_mcap"])

    def update(self, ctx, sids):
        return -ctx.returns(sids, lookback=5).sum()

    def create_targets(self, ctx, scores):
        return C.equal_weight(C.top_fraction(scores, 0.2))


def same(a, b):
    pd.testing.assert_frame_equal(a.daily, b.daily, rtol=0, atol=1e-12)
    assert a.targets.keys() == b.targets.keys()
    key = ["date", "sid"]
    ta, tb = (t.sort_values(key).reset_index(drop=True) for t in (a.trades, b.trades))
    pd.testing.assert_frame_equal(ta, tb[ta.columns], check_dtype=False, rtol=1e-9, atol=1e-12)   # summation order


@pytest.mark.parametrize("fill", ["same_close", "next_close", "next_open"])
def test_toy_market_matches(tmp_path, fill):
    delist = [{"sid": "A", "ticker": "A", "month": pd.Period("2024-02", "M"),
               "last_trade": pd.Timestamp("2024-02-01"), "kind": "forced", "delist_return": -0.30}]
    from test_engine import world as w
    data = w(tmp_path, delist)
    s = Fixed(weights={"A": .5, "C": .3})
    same(simulate(s, data, "2024-01-01", "2024-01-31", costs=SizeTier(), fill=fill),
         simulate_fast(s, data, "2024-01-01", "2024-01-31", costs=SizeTier(), fill=fill))


@pytest.mark.parametrize("fill", ["same_close", "next_close", "next_open"])
def test_real_monthly_strategy_matches(engine_data, fill):
    s = SueLargeCaps()
    same(simulate(s, engine_data, "2024-01-01", "2025-06-30", fill=fill),
         simulate_fast(s, engine_data, "2024-01-01", "2025-06-30", fill=fill))


def test_real_daily_strategy_matches(engine_data):
    s = Reversal()
    for costs in (SizeTier(), Impact(aum=1e8)):
        same(simulate(s, engine_data, "2025-01-01", "2025-03-31", costs=costs),
             simulate_fast(s, engine_data, "2025-01-01", "2025-03-31", costs=costs))


def test_weights_table_matches_a_strategy(tmp_path):
    data = world(tmp_path)
    s = Fixed(weights={"A": .5, "B": .5})
    ref = simulate(s, data, "2024-01-01", "2024-01-31", costs=NoCosts(), fill="next_close")
    w = pd.DataFrame({"A": [.5], "B": [.5]}, index=[pd.Timestamp("2024-01-31")])
    got = simulate_weights(w, data, costs=NoCosts(), fill="next_close")
    assert got.daily["nav"].to_numpy() == pytest.approx(ref.daily["nav"].to_numpy(), abs=1e-12)


def test_weights_must_be_on_sessions(tmp_path):
    w = pd.DataFrame({"A": [1.0]}, index=[pd.Timestamp("2024-01-27")])      # a Saturday
    with pytest.raises(ValueError):
        simulate_weights(w, world(tmp_path))


def test_run_backtest_fast_engine(engine_data):
    from qf.backtest import run_backtest
    kw = dict(data=engine_data, save=False, register=False, analysis=False)
    a = run_backtest(SueLargeCaps(), "2025-01-01", "2025-12-31", **kw)
    b = run_backtest(SueLargeCaps(), "2025-01-01", "2025-12-31", engine="fast", **kw)
    pd.testing.assert_frame_equal(a.monthly, b.monthly, rtol=0, atol=1e-12)
