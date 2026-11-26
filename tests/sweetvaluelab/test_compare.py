"""Comparison report: two hand-made publications, asserting each number."""
from datetime import date

import pytest

from quantlab.sweetvaluelab import compare

from .conftest import D0, D, publish_day


@pytest.fixture
def two(connect):
    """A = v2@D0: T001..T250 by rank. B = v4-test@D: T011..T260, ranks shifted by 10 overall, and T001 dropped to
    last."""
    publish_day(connect, D0, "v2", "primary")
    ranks = {f"T{i:03d}": i - 10 for i in range(11, 261)}
    publish_day(connect, D, "v4-test", "test", ranks=ranks, reasons={"ZZZ": "missing_data"})
    return connect


def test_numbers(two):
    with two() as c:
        r = compare.compare(c, (D0, "v2"), (D, "v4-test"))
    u = r["universe"]
    assert (u["a"], u["b"], u["both"]) == (252, 251, 241)                     # T011..T250 + ZZZ
    assert u["only_a_n"] == 11 and u["only_a"][:3] == ["T001", "T002", "T003"] and "YYY" in u["only_a"]
    assert u["only_b"] == [f"T{i}" for i in range(251, 261)]
    assert u["overlap"] == pytest.approx(241 / 251)
    assert r["graded"] == 240                                                 # ZZZ ungraded on both sides
    assert r["rank_corr"] == pytest.approx(1.0)                              # ranks are only shifted
    assert r["crosstab"][(None, None)] == 1
    assert sum(r["crosstab"].values()) == 241
    # B's S is T011..T035: T011..T025 are also S in A, T026..T035 are A in A
    assert r["crosstab"][("S", "S")] == 15 and r["crosstab"][("A", "S")] == 10
    assert r["same_grade"] == pytest.approx(sum(r["crosstab"][(g, g)] for g in "SABCD") / 240)
    assert r["within_one"] == 1.0
    assert r["movers"] == {"down": [], "up": [], "down_n": 0, "up_n": 0}


def test_movers(connect):
    publish_day(connect, D, "v2", "primary")
    publish_day(connect, D, "v5", "shadow", ranks={f"T{i:03d}": 251 - i for i in range(1, 251)})
    with connect() as c:
        r = compare.compare(c, (D, "v2"), (D, "v5"))
    assert r["rank_corr"] == pytest.approx(-1.0)
    assert r["movers"]["down_n"] == 75 and r["movers"]["up_n"] == 75 and len(r["movers"]["down"]) == 30
    assert r["movers"]["down"][0] == "T001"
    text = compare.render(r)
    assert "Grade comparison: A = v2@2026-11-03, B = v5@2026-11-03" in text and "How to read" in text
    assert "rank correlation -1.000" in text and "From S/A down to C/D: 75" in text


def test_refuses_what_was_not_published(two):
    with two() as c, pytest.raises(ValueError, match="never published"):
        compare.compare(c, (date(2026, 11, 4), "v2"), (D, "v4-test"))


def test_parse_key():
    assert compare.parse_key("v4-test@2026-11-19") == (date(2026, 11, 19), "v4-test")
    with pytest.raises(ValueError):
        compare.parse_key("v4")
