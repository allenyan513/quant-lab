"""对比报告：两次手造的发布，断言各个数字。"""
from datetime import date

import pytest

from quantlab.products.grades import compare

from .conftest import D0, D, publish_day


@pytest.fixture
def two(connect):
    """A = v2@D0：T001..T250 按名次。B = v4-test@D：T011..T260，名次整体错开 10 位，另外把 T001 掉到最后。"""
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
    assert r["graded"] == 240                                                 # ZZZ 两边都没评上
    assert r["rank_corr"] == pytest.approx(1.0)                              # 名次只是整体平移
    assert r["crosstab"][(None, None)] == 1
    assert sum(r["crosstab"].values()) == 241
    # B 的 S 是 T011..T035：其中 T011..T025 在 A 也是 S，T026..T035 在 A 是 A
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
    assert "评级对比：A = v2@2026-11-03，B = v5@2026-11-03" in text and "怎么读" in text
    assert "名次相关 -1.000" in text and "从 S/A 掉到 C/D：75 只" in text


def test_refuses_what_was_not_published(two):
    with two() as c, pytest.raises(ValueError, match="没有发布过"):
        compare.compare(c, (date(2026, 11, 4), "v2"), (D, "v4-test"))


def test_parse_key():
    assert compare.parse_key("v4-test@2026-11-19") == (date(2026, 11, 19), "v4-test")
    with pytest.raises(ValueError):
        compare.parse_key("v4")
