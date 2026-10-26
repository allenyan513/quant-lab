"""Impact costs and capacity, on the made-up market of test_engine."""

import numpy as np
import pandas as pd
import pytest

from qf.sim.capacity import capacity, participation
from qf.sim.costs import SIZE_TIERS, Impact, SizeTier
from qf.sim.engine import simulate
from test_engine import RET, Fixed, nav_after, world

# A trades at ~$100 x 1M shares a day = ~$100M ADV; decided Jan 31 from 4 returns.
SIGMA_A = float(np.std(RET["A"][1:5], ddof=1))


def adv_a() -> float:
    close = 100 * np.cumprod(1 + np.array(RET["A"]))
    return float(np.median(close[:5] * 1e6))


@pytest.mark.parametrize("aum", [1e6, 1e7])
def test_square_root_impact(tmp_path, aum):
    res = simulate(Fixed(weights={"A": 1.0}), world(tmp_path), "2024-01-01", "2024-01-31",
                   costs=Impact(aum=aum), fill="same_close")
    part = aum / adv_a()
    cost = 0.0002 + SIGMA_A * np.sqrt(part)                       # $50B: spread tier 0.02%
    tr = res.trades.set_index("sid").loc["A"]
    assert tr["participation"] == pytest.approx(part)
    assert tr["cost"] == pytest.approx(cost)
    assert nav_after(res, "2024-01-31") == pytest.approx(1 - cost)


def test_impact_is_capped_and_sells_cost_too(tmp_path):
    res = simulate(Fixed(weights={"A": 1.0}), world(tmp_path), "2024-01-01", "2024-01-31",
                   costs=Impact(aum=1e12, max_rate=0.05), fill="same_close")
    assert res.trades["cost"].max() == pytest.approx(0.05)


def test_no_volume_falls_back_to_the_size_table(tmp_path):
    d = world(tmp_path)
    p = d.table("prices_daily").copy()
    p.loc[p["sid"] == "B", "volume"] = 0
    d = d.replace(prices_daily=p)
    res = simulate(Fixed(weights={"B": 1.0}), d, "2024-01-01", "2024-01-31", costs=Impact(aum=1e6),
                   fill="same_close")
    tr = res.trades.set_index("sid").loc["B"]
    assert tr["cost"] == pytest.approx(SizeTier(SIZE_TIERS).rate(pd.Series([5e9])).iloc[0])
    assert np.isnan(tr["participation"])


def test_participation_is_dollar_weighted():
    t = pd.DataFrame({"dollars": [1.0, 99.0], "participation": [0.5, 0.01]})
    p = participation(t)
    assert p["ADV share (median $)"] == 0.01 and p["$ over 10% ADV"] == pytest.approx(0.01)


def test_capacity_costs_grow_with_aum(tmp_path):
    cap = capacity(Fixed(weights={"A": .5, "B": .5}), "2024-01-01", "2024-01-31", aums=(1e6, 1e8, 1e10),
                   fill="same_close", data=world(tmp_path))
    t = cap.table()
    assert list(t.index) == ["SizeTier (P5)", "$1M", "$100M", "$10B"]
    costs = t["costs / year"].iloc[1:].to_numpy()
    assert (np.diff(costs) > 0).all()
    assert "## Capacity" in cap.markdown()
