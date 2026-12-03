"""Ablation tool (quantlab/research/lab/)."""
import dataclasses
from datetime import date

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("lightgbm")

from quantlab.data.portal import DataPortal  # noqa: E402
from quantlab.research import lab  # noqa: E402
from quantlab.research.lab import columns as C  # noqa: E402
from quantlab.research.lab import presets as PR  # noqa: E402
from quantlab.research.lab import train as T  # noqa: E402
from quantlab.research.panel import load_panel  # noqa: E402

FAST = dataclasses.replace(
    PR.get("binary_v1"), name="test_fast", rounds=40, seeds=(0,), checkpoints=(10, 40),
    trees={**PR.TREES, "min_data_in_leaf": 50, "num_threads": 2})


def _synthetic(seed: int = 0) -> pd.DataFrame:
    """Fake panel: one rating date per month over 2008-2023, 300 stocks a day. `good` decides part of who "beats",
    `noise` is unrelated to the answer."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2008-01-01", "2023-12-01", freq="MS")
    n = 300
    rows = []
    for d in dates:
        x = rng.normal(size=(n, len(PR.BASE_8)))
        good, noise = rng.normal(size=n), rng.normal(size=n)
        excess = 0.6 * good + rng.normal(size=n)
        frame = pd.DataFrame(x, columns=list(PR.BASE_8))
        frame = frame.assign(date=d, sid=np.arange(n), symbol=[f"S{i:03d}" for i in range(n)], adv_60d=1e7,
                             good=good, noise=noise, excess_3m=excess, beat_3m=(excess > 0.3).astype(float))
        rows.append(frame)
    return pd.concat(rows, ignore_index=True).sort_values(["date", "sid"]).reset_index(drop=True)


@pytest.fixture(scope="module")
def synthetic():
    return _synthetic()


@pytest.mark.slow
def test_informative_column_is_found(synthetic):
    r = lab.ablate_panel(synthetic, FAST, 3, ["good"])
    c = r.comparison
    assert c.diff_mean > 0 and c.diff_t >= 2, r.headline()
    assert c.rules["diff>0,t>=2"] and c.rules["diff>0 in both periods"]
    assert r.add_fit.importance["good"].mean() > r.add_fit.importance[list(PR.BASE_8)].mean().max()


@pytest.mark.slow
def test_noise_column_is_not_found(synthetic):
    r = lab.ablate_panel(synthetic, FAST, 3, ["noise"])
    assert not r.comparison.rules["diff>0,t>=2"], r.headline()
    assert not r.comparison.useful


def test_market_column_alone_cannot_rank(synthetic):
    """A column that is the same for everyone on a day: a model cannot rank by it alone, so design must not rank it
    (otherwise it is all constants like 0.5)."""
    p = synthetic.assign(rate=synthetic["date"].dt.month.astype(float))
    x = T.design(p, ["roic"], ["rate"])
    assert (x.groupby(p["date"])["rate"].nunique() == 1).all()
    assert x["rate"].nunique() == 12                        # raw values, not ranked


def test_split_leaves_a_gap():
    dates = pd.Series(pd.date_range("2010-01-01", "2014-12-01", freq="MS"))
    for h in (3, 12):
        train, test = T.split(dates, 2014, h)
        assert dates[train].max() < pd.Timestamp(2014, 1, 1) - pd.DateOffset(months=h)
        assert (dates[test].dt.year == 2014).all()


@pytest.mark.slow
def test_figures_render(synthetic):
    r = lab.ablate_panel(synthetic.assign(rate=synthetic["date"].dt.month.astype(float)), FAST, 3, ["good"], ["rate"])
    figs = r.figures()
    assert {"yearly", "deciles", "shape", "importance", "curve", "profile"} <= set(figs)
    assert list(r.summary().index) == ["Baseline", "Added", "Difference"]


# -- point-in-time: prototype columns and market series --


def test_prototype_cannot_see_the_future(store):
    seen = []

    @lab.column("_probe")
    def probe(portal, on, sids):
        seen.append((on, portal.visible_through))
        with pytest.raises(AttributeError):
            portal.store                                     # noqa: B018
        with pytest.raises(PermissionError):
            portal.at(None)                                  # switch to the last day of the data: looking forward is not allowed
        portal.at(on)                                        # the same moment (the feature library calls it this way): allowed
        return pd.Series(1.0, index=sids)

    panel = load_panel(store, horizons=(3,))
    panel = panel[panel["date"] <= pd.Timestamp(2021, 6, 30)].sort_values(["date", "sid"]).reset_index(drop=True)
    v = C.compute_column(store, "_probe", panel)
    assert v.notna().all()
    assert seen and all(vt < on for on, vt in seen)          # rating date D only sees trading days before D


def test_prototype_matches_existing_column(store):
    """Rewrite an existing feature (roic) as a prototype column: the result is exactly the same as in the features
    table."""
    from quantlab.features.api import inputs
    from quantlab.features.registry import FEATURES

    @lab.column("_roic_again")
    def roic_again(portal, on, sids):
        x = inputs(portal, on, ["roic"])
        return pd.Series(FEATURES["roic"].func(x), dtype="float64").reindex(sids)

    panel = load_panel(store, horizons=(3,)).sort_values(["date", "sid"]).reset_index(drop=True)
    panel = panel[panel["date"] <= pd.Timestamp(2021, 12, 31)].reset_index(drop=True)
    v = C.compute_column(store, "_roic_again", panel)
    assert v.notna().sum() > 100
    pd.testing.assert_series_equal(v, panel["roic"].astype("float64"), check_names=False)


def test_market_series_and_cache(store, tmp_path):
    calls = []

    @lab.market("_spy_days")
    def spy_days(portal, on):
        calls.append(on)
        return float(len(portal.sessions()))                 # how many trading days up to D: only uses the past

    panel = load_panel(store, horizons=(3,)).sort_values(["date", "sid"]).reset_index(drop=True)
    a = C.compute_market(store, "_spy_days", panel, tmp_path)
    n = len(calls)
    b = C.compute_market(store, "_spy_days", panel, tmp_path)   # the second time everything comes from the cache
    assert len(calls) == n
    pd.testing.assert_series_equal(a, b)
    assert (a.groupby(panel["date"]).nunique() == 1).all()
    d0 = panel["date"].min().date()
    assert a[panel["date"] == pd.Timestamp(d0)].iloc[0] == len(DataPortal(store, as_of=d0).sessions())


def test_ablate_end_to_end_on_fake_store(fresh_store, monkeypatch):
    """The same path as the command line: read the panel, compute prototype columns, train both sides, register (no
    database configured, only the local run directory is written)."""
    # The features table of the fake data has only 3 features (from 2020)
    monkeypatch.setitem(PR.PRESETS, "test_fast", dataclasses.replace(
        FAST, features=("roic", "earnings_yield"), first_test_year=2021))

    @lab.column("_cap_again")
    def cap_again(portal, on, sids):
        return portal.market_cap(sids)["market_cap"].reindex(sids)

    from quantlab.core.settings import Settings
    store = fresh_store
    r = lab.ablate(["_cap_again"], horizon=3, preset="test_fast", store=store,
                   settings=Settings(data_root=store.root, code_version="test"))
    assert r.run_id and (store.root / "runs" / r.run_id / "ablation.json").exists()
    assert r.trial >= 1
    assert r.comparison.horizon == 3
    assert date(2021, 1, 1) <= r.panel["date"].min().date()
