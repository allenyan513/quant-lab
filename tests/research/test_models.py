"""Models v4 and v5 (strategies/long_12m/)."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quantlab import models
from quantlab.core.settings import REPO

long_v4, long_v5 = models.get("v4"), models.get("v5")     # strategies/long_12m/model_v4.py, model_v5.py

REASONS = ("not_found", "missing_data")


@pytest.fixture(scope="module")
def day(monthly) -> pd.DataFrame:
    """One grading date on the fake data, only rows with in_universe, row index sid."""
    d = monthly[monthly["date"] == monthly["date"].max()]
    return d[d["in_universe"]].set_index("sid")


def test_registry():
    assert models.all_versions() == ["short_v1", "v4", "v5"]
    assert models.all_versions("grades") == ["v4", "v5"]
    assert models.all_versions("grades_short") == ["short_v1"]
    assert models.get("v4") is long_v4 and models.get("v5") is long_v5
    with pytest.raises(KeyError):
        models.get("v2")
    # each model lives with the strategy that uses it, its file named after its version (2026-12-03)
    where = {v: Path(models.get(v).__file__).relative_to(REPO).as_posix() for v in models.all_versions()}
    assert where == {"short_v1": "strategies/short_7d/model_short_v1.py", "v4": "strategies/long_12m/model_v4.py",
                     "v5": "strategies/long_12m/model_v5.py"}


@pytest.mark.parametrize("m", [long_v4, long_v5])
def test_contract_attributes(m):
    assert m.PRODUCT == "grades" and m.SCHEMA == 2 and m.UNIVERSE == "us_top3000_adv1m"
    assert set(m.FEATURES) <= {"roic", "earnings_yield", "profit_stability"} and m.DESCRIPTION


def test_v4_hand_example():
    x = pd.DataFrame({"roic": [0.1, 0.2, np.nan, 0.3], "earnings_yield": [0.05, np.nan, 0.1, 0.01],
                      "symbol": ["A", "B", "C", "D"]}, index=pd.Index([1, 2, 3, 4], name="sid"))
    s, reasons = long_v4.score(x)
    # ROIC ranks among the three: 1/3, 2/3, -, 1; earnings yield ranks among the three: 2/3, -, 1, 1/3
    assert s[1] == pytest.approx(0.5) and s[2] == pytest.approx(2 / 3) and s[4] == pytest.approx(2 / 3)
    assert pd.isna(s[3]) and reasons == {3: "missing_data"}


@pytest.mark.parametrize("m", [long_v4, long_v5])
def test_pure(m, day):
    a, ra = m.score(day)
    b, rb = m.score(day.copy())
    pd.testing.assert_series_equal(a, b)
    assert ra == rb
    shuffled = day.sample(frac=1.0, random_state=7)
    c, rc = m.score(shuffled)
    pd.testing.assert_series_equal(a, c.reindex(a.index))
    assert rc == ra
    assert all(r in REASONS for r in ra.values())


def test_v4_needs_roic(day):
    s, reasons = long_v4.score(day)
    assert (s.isna() == day["roic"].isna()).all()
    assert set(reasons) == set(day.index[day["roic"].isna()])


def _order(scores, symbol) -> list:
    """sids by score, best first; ties broken by symbol (how readers rank a result file)."""
    s = scores.dropna()
    return sorted(s.index, key=lambda sid: (-s[sid], symbol[sid]))


def test_v5_top30_reordered_and_rest_unchanged(day):
    v4, r4 = long_v4.score(day)
    v5, r5 = long_v5.score(day)
    assert r4 == r5
    o4, o5 = _order(v4, day["symbol"]), _order(v5, day["symbol"])
    k = long_v5._top_count(len(o4))
    top4 = set(o4[:k])
    assert top4 == set(o5[:k])                                   # the same stocks are still the top 30%
    rest = v4.index.difference(list(top4))
    pd.testing.assert_series_equal(v5[rest], v4[rest])           # the other 70% are identical stock by stock
    assert (v5[list(top4)] >= 1).all() and (v4.dropna() <= 1).all()
    stab = day.loc[list(top4), "profit_stability"]
    best = o5[:sum(10 * i < len(o5) for i in range(len(o5)))]    # the first 10%
    if stab.notna().all():
        assert stab[best].min() >= stab.drop(best).max()         # the first 10% are the steadiest profits among the top 30%


def test_v5_top_count_is_30_percent():
    assert [long_v5._top_count(n) for n in (1, 3, 4, 7, 10, 11, 100)] == [1, 1, 2, 3, 3, 4, 30]


def test_v5_ties_broken_by_symbol():
    """Ties on the boundary of the top 30%: code alphabetical order decides who gets into the top 30%."""
    n = 10                                                       # top 30% = 3 stocks
    x = pd.DataFrame({"roic": [0.9, 0.8, 0.5, 0.5, 0.1, 0.2, 0.3, 0.05, 0.04, 0.03],
                      "earnings_yield": [0.9, 0.8, 0.5, 0.5, 0.1, 0.2, 0.3, 0.05, 0.04, 0.03],
                      "profit_stability": np.linspace(-1, 0, n),
                      "symbol": ["J", "I", "Z", "B", "E", "F", "G", "H", "C", "D"]},
                     index=pd.Index(range(1, n + 1), name="sid"))
    v5, _ = long_v5.score(x)
    top = set(v5.index[v5 >= 1])
    assert top == {1, 2, 4}                                      # sid 3 (Z) and 4 (B) tie, B ranks first
