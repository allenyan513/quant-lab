"""M2 acceptance: the engine reproduces P10.5 (p10-earnings-drift/final_test.py).

Same universe (P6's legacy `eligible`), same timing (same_close), same costs,
benchmark = the universe held equal / size weighted at no cost. Targets from
output_final_test.log, 44 months of returns 2023-02 .. 2026-09.
"""

import pytest

from qf import Data
from qf.analytics.performance import versus
from qf.backtest import run_backtest
from strategies.roc_large_caps import RocLargeCaps
from strategies.sue_large_caps import SueLargeCaps

#                         strategy/yr bench/yr active/mo NW t ahead turnover/yr
P10 = {"sue": (SueLargeCaps(), "universe_equal", .183, .117, .0051, 2.9, .70, 3.32),
       "roc": (RocLargeCaps(), "universe_size", .276, .204, .0051, 2.2, .66, 0.42)}


@pytest.fixture(scope="module")
def legacy(store):
    return Data(store, engine=True, universe="p6")


@pytest.mark.parametrize("name", list(P10))
def test_reproduces_p10_5(legacy, name):
    strat, bench, s_yr, b_yr, act, t, ahead, turn = P10[name]
    run = run_backtest(strat, "2023-01-01", "2026-08-31", universe="p6", fill="same_close",
                       data=legacy, save=False)
    m = run.monthly
    assert len(m) == 44
    v = versus(m["strategy"], m[bench])
    print(f"\n{name}: {v['strategy / year']:+.1%} vs {v['benchmark / year']:+.1%}, active "
          f"{v['active / month'] * 100:+.2f}%/mo (t {v['NW t']:+.1f}), ahead {v['months ahead']:.0%}, "
          f"turnover {run.result.turnover_per_year():.0%}")
    assert v["strategy / year"] == pytest.approx(s_yr, abs=0.002)
    assert v["benchmark / year"] == pytest.approx(b_yr, abs=0.002)
    assert v["active / month"] == pytest.approx(act, abs=0.0002)
    assert v["NW t"] == pytest.approx(t, abs=0.15)
    assert v["months ahead"] == pytest.approx(ahead, abs=0.03)
    assert run.result.turnover_per_year() == pytest.approx(turn, abs=0.03)
