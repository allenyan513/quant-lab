"""quantlab/research/ff.py: reading Fama-French factors and regressing on them."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantlab.research.ff import alpha, ff_factors


def test_ff_factors_reads_latest_version_or_as_known(fresh_store):
    f = ff_factors(fresh_store)
    assert list(f.columns) == ["mkt_rf", "smb", "hml", "rmw", "cma", "mom", "rf"]
    assert f.index.is_monotonic_increasing and (f.index == f.index.to_period("M").to_timestamp("M")).all()
    day = f.index[5]
    old = fresh_store.read("ff_factors", where="freq = 'M' and date = ?", params=[day]).iloc[0]
    txn = fresh_store.begin("rewrite one month")
    txn.append("ff_factors", pd.DataFrame([{**old.to_dict(), "version": 2, "hml": 0.5,
                                            "known_date": pd.Timestamp("2025-01-02")}]))
    txn.commit()
    from quantlab.data.store import Store
    s = Store(fresh_store.root)
    assert ff_factors(s).loc[day, "hml"] == 0.5                                  # takes the latest version by default
    assert ff_factors(s, known_by=date(2024, 12, 31)).loc[day, "hml"] == pytest.approx(old["hml"])   # the version of the time


def test_alpha_recovers_known_coefficients(store):
    f = ff_factors(store)
    rng = np.random.default_rng(0)
    y = 0.004 + 0.5 * f["mkt_rf"] - 0.3 * f["hml"] + rng.normal(0, 0.001, len(f))
    y.index = y.index.to_period("M").to_timestamp()                            # month-start dates also match
    r = alpha(y, f, model="ff5")
    assert r["alpha"] == pytest.approx(0.004, abs=5e-4)
    assert r["coef"]["mkt_rf"] == pytest.approx(0.5, abs=0.02) and r["coef"]["hml"] == pytest.approx(-0.3, abs=0.02)
    assert r["coef"]["smb"] == pytest.approx(0, abs=0.02) and r["r2"] > 0.95 and r["n"] == len(f)
    assert r["t"]["alpha"] > 5 and np.isfinite(r["t_nw"]["alpha"])
    long_only = alpha(y + f["rf"].to_numpy(), f, model="capm", subtract_rf=True)
    assert long_only["coef"]["mkt_rf"] == pytest.approx(0.5, abs=0.05)


def test_alpha_needs_enough_overlap(store):
    f = ff_factors(store)
    with pytest.raises(ValueError):
        alpha(pd.Series([0.01, 0.02], index=pd.to_datetime(["1990-01-31", "1990-02-28"])), f)
