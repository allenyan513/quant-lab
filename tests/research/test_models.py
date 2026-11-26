"""Models v4 and v5."""
import numpy as np
import pandas as pd
import pytest

from quantlab import models
from quantlab.models import long_v4, long_v5
from quantlab.sweetvaluelab.contracts import grades as contract


@pytest.fixture(scope="module")
def day(monthly) -> pd.DataFrame:
    """One rating date on the fake data, only rows with in_universe, row index sid."""
    d = monthly[monthly["date"] == monthly["date"].max()]
    return d[d["in_universe"]].set_index("sid")


def test_registry():
    assert models.all_versions() == ["short_v1", "v4", "v5"]
    assert models.all_versions("grades") == ["v4", "v5"]
    assert models.all_versions("grades_short") == ["short_v1"]
    assert models.get("v4") is long_v4 and models.get("v5") is long_v5
    with pytest.raises(KeyError):
        models.get("v2")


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
    assert all(r in contract.REASONS for r in ra.values())


def test_v4_needs_roic(day):
    s, reasons = long_v4.score(day)
    assert (s.isna() == day["roic"].isna()).all()
    assert set(reasons) == set(day.index[day["roic"].isna()])


def _grades(scores, symbol):
    g = contract.assign(scores.dropna().rename(symbol), schema=2)
    return pd.Series(g["grade"].to_numpy(), index=symbol.reset_index().set_index("symbol").loc[g.index, "sid"])


def test_v5_top30_is_s_plus_a_and_rest_unchanged(day):
    v4, r4 = long_v4.score(day)
    v5, r5 = long_v5.score(day)
    assert r4 == r5
    g4, g5 = _grades(v4, day["symbol"]), _grades(v5, day["symbol"])
    top4 = set(g4.index[g4.isin(["S", "A"])])
    assert top4 == set(g5.index[g5.isin(["S", "A"])])            # the same set of stocks is still S plus A
    rest = v4.index.difference(list(top4))
    pd.testing.assert_series_equal(v5[rest], v4[rest])           # B, C, D are identical stock by stock
    assert (v5[list(top4)] >= 1).all() and (v4.dropna() <= 1).all()
    stab = day.loc[list(top4), "profit_stability"]
    s_names = g5.index[g5 == "S"]
    if stab.notna().all():
        assert stab[s_names].min() >= stab.drop(s_names).max()   # S is the one with the steadiest profit among these 30%


def test_v5_top_count_matches_grade_index():
    for n in range(1, 60):
        assert long_v5._top_count(n) == sum(contract.grade_index(i, n, 2) <= 1 for i in range(n))


def test_v5_ties_broken_by_symbol():
    """Ties on the boundary of the top 30%: code alphabetical order decides who gets into the top 30%, consistent with
    contract.assign."""
    n = 10                                                       # top 30% = 3 stocks
    x = pd.DataFrame({"roic": [0.9, 0.8, 0.5, 0.5, 0.1, 0.2, 0.3, 0.05, 0.04, 0.03],
                      "earnings_yield": [0.9, 0.8, 0.5, 0.5, 0.1, 0.2, 0.3, 0.05, 0.04, 0.03],
                      "profit_stability": np.linspace(-1, 0, n),
                      "symbol": ["J", "I", "Z", "B", "E", "F", "G", "H", "C", "D"]},
                     index=pd.Index(range(1, n + 1), name="sid"))
    v5, _ = long_v5.score(x)
    top = set(v5.index[v5 >= 1])
    assert top == {1, 2, 4}                                      # sid 3 (Z) and 4 (B) tie, B ranks first
