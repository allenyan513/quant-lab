"""The trial registry and the deflated Sharpe ratio."""

import numpy as np
import pandas as pd
import pytest

from qf.analytics.stats import deflated_sharpe, expected_max_sharpe, probabilistic_sharpe, sharpe_moments
from qf.backtest import run_backtest
from qf.runs import Registry
from qf.sim.costs import NoCosts
from test_engine import Fixed, world


def test_deflated_sharpe_matches_the_paper():
    # Bailey & Lopez de Prado (2014), section 4: SR 2.5 a year from 1,250 days,
    # skew -3, kurtosis 10, 100 trials whose Sharpes vary by 0.5 a year.
    sr0 = expected_max_sharpe(100, 0.5 / 250)
    assert sr0 * np.sqrt(250) == pytest.approx(1.789, abs=0.001)
    assert probabilistic_sharpe(2.5 / np.sqrt(250), 1250, -3, 10, sr0) == pytest.approx(0.9004, abs=0.0001)


def test_more_trials_deflate_more():
    rng = np.random.default_rng(0)
    r = pd.Series(rng.normal(0.01, 0.04, 60))
    m = sharpe_moments(r)
    one = deflated_sharpe(m["sharpe"], m["n"], [m["sharpe"]], m["skew"], m["kurtosis"])
    many = deflated_sharpe(m["sharpe"], m["n"], [*rng.normal(0, 0.15, 49), m["sharpe"]], m["skew"], m["kurtosis"])
    assert one["DSR"] == pytest.approx(one["PSR"]) and one["SR0"] == 0
    assert many["trials"] == 50 and many["DSR"] < one["DSR"]


def test_registry_counts_versions_not_reruns(tmp_path, registry):
    data = world(tmp_path)
    kw = dict(costs=NoCosts(), fill="same_close", data=data, save=False)
    a = run_backtest(Fixed(weights={"A": 1.0}), "2024-01-01", "2024-01-31", **kw)
    again = run_backtest(Fixed(weights={"A": 1.0}), "2024-01-01", "2024-01-31", **kw)
    b = run_backtest(Fixed(weights={"B": 1.0}), "2024-01-01", "2024-01-31", **kw)
    reg = Registry(registry)
    assert len(reg.entries("fixed")) == 3 and len(list(registry.glob("*.json"))) == 3
    assert (a.trials["versions"], again.trials["versions"], b.trials["versions"]) == (1, 1, 2)
    assert b.trials["runs"] == 3          # (one month of data: no Sharpe to deflate here)
    t = reg.trials("fixed")
    assert len(t) == 2 and sorted(t["runs"]) == [1, 2]
    assert "universe_equal sharpe" in t.columns
    assert reg.summary().loc[("backtest", "fixed"), "versions"] == 2


def test_unregistered_run_still_counts_itself(tmp_path, registry):
    run = run_backtest(Fixed(weights={"A": 1.0}), "2024-01-01", "2024-01-31", costs=NoCosts(),
                       fill="same_close", data=world(tmp_path), save=False, register=False)
    assert run.trials["versions"] == 1 and not run.trials["registered"]
    assert not Registry(registry).entries()
    assert "## Trials" in run.report()
