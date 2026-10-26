"""Long-short accounting (borrow fees, margin) and the optimiser."""

import warnings

import numpy as np
import pandas as pd
import pytest

from qf.sim.costs import NoCosts
from qf.sim.engine import simulate
from qf.sim.fast import simulate_fast
from qf.sim.financing import Financing
from qf.strategy.optimize import optimize
from strategies.sue_market_neutral import SueMarketNeutral
from test_engine import DAYS, RET, Fixed, nav_after, world
from test_fast import same


def test_short_pays_its_borrow_fee(tmp_path):
    res = simulate(Fixed(weights={"A": 1.0, "B": -1.0}), world(tmp_path), "2024-01-01", "2024-01-31",
                   costs=NoCosts(), fill="same_close")
    fee = 0.006 / 252                                             # B is $5B: 0.6% a year
    wa, wb, cash, nav = 1.0, -1.0, 1.0, 1.0
    for i in range(5, 8):                                          # Feb 1, 2, 5
        wa, wb = wa * (1 + RET["A"][i]), wb * (1 + RET["B"][i])
        g = wa + wb + cash
        nav, wa, wb, cash = nav * g, wa / g, wb / g, cash / g
        carry = wb * fee                                           # negative: a cost
        nav, wa, wb, cash = nav * (1 + carry), wa / (1 + carry), wb / (1 + carry), (cash + carry) / (1 + carry)
    assert nav_after(res, DAYS[-1]) == pytest.approx(nav)
    assert res.daily.loc[DAYS[-1], "short"] == pytest.approx(-wb)
    assert res.daily["financing"].iloc[-1] == pytest.approx(-carry)


def test_target_above_the_margin_limit_is_scaled(tmp_path):
    res = simulate(Fixed(weights={"A": 2.0, "B": -2.0}), world(tmp_path), "2024-01-01", "2024-01-31",
                   costs=NoCosts(), fill="same_close")
    t = res.targets[pd.Timestamp("2024-01-31")]
    assert t["A"] == pytest.approx(1.0) and t["B"] == pytest.approx(-1.0)


def test_a_crash_on_margin_triggers_a_call(tmp_path):
    d = world(tmp_path)
    p = d.table("prices_daily").copy()
    p.loc[(p["sid"] == "A") & (p["date"] == DAYS[5]), "ret"] = -0.45      # Feb 1
    d = d.replace(prices_daily=p)
    for sim in (simulate, simulate_fast):
        res = sim(Fixed(weights={"A": 2.0}), d, "2024-01-01", "2024-01-31", costs=NoCosts(), fill="same_close")
        day = res.daily.loc[DAYS[5]]
        assert bool(day["margin_call"]) and day["long"] == pytest.approx(2.0)   # cut back to 2x equity
        assert not res.daily["margin_call"].iloc[6:].any()


def test_cash_and_margin_loan_rates():
    f = Financing(rf=True, spread=0.01)
    assert f.carry(np.array([0.5]), np.array([0.0]), 0.5, 0.001) == pytest.approx(0.0005)
    assert f.carry(np.array([2.0]), np.array([0.0]), -1.0, 0.001) == pytest.approx(-0.001 - 0.01 / 252)
    assert Financing().carry(np.array([1.0]), np.array([0.0]), 0.0, 0.001) == 0.0      # long-only: free


def test_long_short_engines_agree(engine_data):
    for opt in (False, True):
        s = SueMarketNeutral(optimizer=opt)
        same(simulate(s, engine_data, "2024-01-01", "2024-12-31"),
             simulate_fast(SueMarketNeutral(optimizer=opt), engine_data, "2024-01-01", "2024-12-31"))


# --- the optimiser -----------------------------------------------------------
def problem(n=200, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.Index([f"s{i}" for i in range(n)])
    return (pd.Series(rng.normal(size=n), index=idx), pd.Series(rng.choice(list("abcde"), n), index=idx),
            pd.Series(rng.uniform(0.3, 1.8, n), index=idx))


def test_long_short_constraints_hold():
    alpha, sec, bt = problem()
    w = optimize(alpha, sectors=sec, betas=bt, net=0.0, gross=2.0, max_weight=0.03,
                 sector_neutral=True, beta_neutral=True)
    assert w.sum() == pytest.approx(0, abs=1e-9) and w.abs().sum() <= 2 + 1e-9
    assert w.abs().max() <= 0.03 + 1e-9
    assert w.groupby(sec).sum().abs().max() < 1e-9
    assert (w * bt).sum() == pytest.approx(0, abs=1e-9)
    assert (w * alpha).sum() > 0 and np.corrcoef(w, alpha)[0, 1] > 0.5


def test_turnover_cap_and_costs():
    alpha, sec, bt = problem()
    w0 = optimize(alpha, sectors=sec, net=0.0, sector_neutral=True)
    new_alpha = problem(seed=1)[0]
    w1 = optimize(new_alpha, w0, sectors=sec, net=0.0, sector_neutral=True, turnover=0.2)
    assert w1.sub(w0, fill_value=0).abs().sum() / 2 <= 0.2 + 1e-9
    free = optimize(new_alpha, w0, sectors=sec, net=0.0, sector_neutral=True)
    dear = optimize(new_alpha, w0, sectors=sec, net=0.0, sector_neutral=True, cost=10.0)
    assert dear.sub(w0, fill_value=0).abs().sum() < free.sub(w0, fill_value=0).abs().sum()
    assert dear.sub(w0, fill_value=0).abs().sum() < 1e-9                  # costs above any alpha: hold


def test_long_only_matches_benchmark_sectors():
    alpha, sec, _ = problem()
    bench = pd.Series(1 / len(alpha), index=alpha.index)
    w = optimize(alpha, sectors=sec, bench=bench, net=1.0, gross=1.0, max_weight=0.02, sector_neutral=True)
    assert (w >= 0).all() and w.sum() == pytest.approx(1)
    pd.testing.assert_series_equal(w.groupby(sec).sum(), bench.groupby(sec).sum(), atol=1e-9)


def test_infeasible_turnover_cap_is_dropped_with_a_warning():
    alpha, sec, _ = problem()
    lopsided = pd.Series(0.01, index=alpha.index[:100])              # all long: far from neutral
    with pytest.warns(UserWarning, match="turnover cap"):
        w = optimize(alpha, lopsided, sectors=sec, net=0.0, sector_neutral=True, turnover=0.05)
    assert w.sum() == pytest.approx(0, abs=1e-9)
