"""The main benchmark follows the strategy's weighting; SPY is a market line
bought at the first fill and held (qf/backtest.py main_first, hold_etf)."""

import pandas as pd
import pytest

from qf import DataStore
from qf.backtest import main_first, run_backtest
from qf.sim.costs import NoCosts
from test_engine import DAYS, Fixed, world

SPY = [400.0, 404.0, 402.0, 408.0, 410.0, 406.0, 412.0, 415.0]     # one close per toy session


class SizeWeighted(Fixed):
    name = "size_weighted"
    params = {"weights": {"A": .9, "C": .1}, "weighting": "size"}


def with_spy(tmp_path, closes=SPY):
    DataStore(tmp_path).write("etf_daily", pd.DataFrame({"symbol": "SPY", "date": DAYS[:len(closes)],
                                                         "adj_close": closes}))
    return world(tmp_path)


def test_the_benchmark_weighted_like_the_strategy_comes_first():
    assert main_first(SizeWeighted(), ("equal", "size")) == ("size", "equal")
    assert main_first(Fixed(weights={"A": 1.0}), ("equal", "size")) == ("equal", "size")   # no weighting param
    assert main_first(SizeWeighted(), ("equal",)) == ("equal",)                           # not asked for: unchanged


# Decided at Jan 31's close (410). same_close buys there; next_close buys at
# Feb 1's close (406). Either way it is held to Feb 5 (415), the toy's last day.
@pytest.mark.parametrize("fill, bought, feb", [("same_close", "2024-01-31", 415 / 410 - 1),
                                               ("next_close", "2024-02-01", 415 / 406 - 1)])
def test_spy_is_bought_at_the_first_fill_and_held(tmp_path, fill, bought, feb):
    run = run_backtest(SizeWeighted(), "2024-01-01", "2024-01-31", costs=NoCosts(), fill=fill,
                       data=with_spy(tmp_path), save=False, register=False, analysis=False)
    assert run.config["benchmarks"] == ["universe_size", "universe_equal", "SPY"]
    assert run.monthly.loc[pd.Period("2024-02", "M"), "SPY"] == pytest.approx(feb)
    nav = run.benchmarks["SPY"].daily["nav"]
    assert nav.loc[:pd.Timestamp(bought)].eq(1.0).all() and nav.iloc[-1] == pytest.approx(1 + feb)


def test_no_spy_in_the_store_means_no_line(tmp_path):
    run = run_backtest(SizeWeighted(), "2024-01-01", "2024-01-31", costs=NoCosts(), fill="same_close",
                       data=world(tmp_path), save=False, register=False, analysis=False)
    assert "SPY" not in run.benchmarks


def test_a_missing_spy_close_while_held_stops_the_run(tmp_path):
    with pytest.raises(ValueError, match="qf data update"):
        run_backtest(SizeWeighted(), "2024-01-01", "2024-01-31", costs=NoCosts(), fill="same_close",
                     data=with_spy(tmp_path, SPY[:-1]), save=False, register=False, analysis=False)


def test_spy_closes_before_the_first_fill_are_not_needed(tmp_path):
    # next_close buys on Feb 1: the gap on Jan 31, the decision day itself, does not matter
    DataStore(tmp_path).write("etf_daily", pd.DataFrame({"symbol": "SPY", "date": DAYS.delete(4),
                                                         "adj_close": SPY[:4] + SPY[5:]}))
    run = run_backtest(SizeWeighted(), "2024-01-01", "2024-01-31", costs=NoCosts(), fill="next_close",
                       data=world(tmp_path), save=False, register=False, analysis=False)
    assert run.monthly.loc[pd.Period("2024-02", "M"), "SPY"] == pytest.approx(415 / 406 - 1)
