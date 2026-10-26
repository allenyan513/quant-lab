"""Exposures, attribution, bootstrap intervals, rolling figures and the HTML report."""

import numpy as np
import pandas as pd
import pytest

from qf.analytics import attribution as A
from qf.analytics import exposures as E
from qf.analytics import performance as P
from qf.analytics.stats import block_bootstrap
from qf.backtest import run_backtest
from qf.sim.costs import NoCosts
from qf.sim.engine import Result
from test_engine import world

DAY = pd.Timestamp("2024-01-31")


def two_sectors(tmp_path):
    d = world(tmp_path)
    m = d.table("monthly").copy()
    m["sector"] = ["Tech", "Tech", "Energy"]
    m["size"] = [3.0, 2.0, 1.0]
    return d.replace(monthly=m)


def held(weights: dict) -> Result:
    return Result(strategy={}, fill="same_close", costs={}, daily=pd.DataFrame(), trades=pd.DataFrame(),
                  targets={DAY: pd.Series(weights, dtype=float)})


def test_brinson_adds_up_to_the_active_return(tmp_path):
    data = two_sectors(tmp_path)
    ret = pd.DataFrame({"A": [.10], "B": [-.02], "C": [.03]}, index=pd.PeriodIndex(["2024-02"], freq="M"))
    wp, wb = {"A": .7, "C": .3}, {"A": 1 / 3, "B": 1 / 3, "C": 1 / 3}
    parts = A.brinson(held(wp), held(wb), data, returns=ret)
    active = sum(w * ret.iloc[0][s] for s, w in wp.items()) - sum(w * ret.iloc[0][s] for s, w in wb.items())
    assert parts[list(A.PARTS)].to_numpy().sum() == pytest.approx(active)
    tech = parts.set_index("sector").loc["Tech"]
    # Tech: 70% vs 67%; in the strategy A alone (+10%), in the benchmark A and B (+4%)
    assert tech["selection"] == pytest.approx(2 / 3 * (.10 - .04))


def test_sector_weights_and_style_exposures(tmp_path):
    data = two_sectors(tmp_path)
    r = held({"A": .5, "C": .5})
    sw = E.sector_weights(r, data)
    assert sw.loc[DAY, "Tech"] == pytest.approx(.5) and sw.loc[DAY, "Energy"] == pytest.approx(.5)
    st = E.style_exposures(r, data, styles={"size": "size"})
    z = (pd.Series([3.0, 2.0, 1.0]) - 2.0) / 1.0                 # sizes 3, 2, 1: mean 2, std 1
    assert st.loc[DAY, "size"] == pytest.approx(.5 * z[0] + .5 * z[2])
    act = E.active(sw, E.sector_weights(held({"A": 1.0}), data))
    assert act.loc[DAY, "Energy"] == pytest.approx(.5)


def test_bootstrap_interval_covers_the_mean():
    x = pd.Series(np.random.default_rng(1).normal(0.01, 0.03, 120))
    lo, hi = block_bootstrap(x, np.mean, n=1000, block=3)
    assert lo < x.mean() < hi and hi - lo < 0.02
    assert np.isnan(block_bootstrap(x.iloc[:4], np.mean)[0])       # too short to resample


def test_rolling_active_return():
    idx = pd.period_range("2020-01", periods=24, freq="M")
    r, b = pd.Series(0.02, index=idx), pd.Series(0.01, index=idx)
    roll = P.rolling(r, {"b": b})
    assert roll["return"].isna().sum() == 11
    assert roll["active vs b"].iloc[-1] == pytest.approx(1.02 ** 12 - 1.01 ** 12)
    c = P.confidence(r + np.random.default_rng(0).normal(0, .01, 24), {"b": b}, n=200)
    assert (c["low"] <= c["estimate"]).all() and (c["estimate"] <= c["high"]).all()


def test_html_report_renders(tmp_path):
    run = run_backtest_toy(tmp_path)
    page = run.html()
    assert page.startswith("<!doctype html>") and "<svg" in page and "Growth of $1" in page
    assert page.count("<figure") >= 2 and "<script>" in page          # one month of toy data: no Sharpe, so NaNs are expected
    path = run.save(tmp_path / "runs")
    assert (tmp_path / "runs" / run.id / "report.html").exists() and path


def run_backtest_toy(tmp_path):
    from test_engine import Fixed
    return run_backtest(Fixed(weights={"A": .5, "C": .5}), "2024-01-01", "2024-01-31", costs=NoCosts(),
                        fill="same_close", data=two_sectors(tmp_path), save=False)
