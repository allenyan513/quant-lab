"""grade_day and validate, with fake data (the features table) and fake models."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantlab.contracts.errors import GradeError
from quantlab.data.portal import DataPortal
from quantlab.sweetvaluelab import daily
from quantlab.sweetvaluelab.contracts import grades as contract
from quantlab.sweetvaluelab.contracts.payload import payload_hash
from quantlab.sweetvaluelab.daily import expected_counts, grade_day, validate
from quantlab.testing import cases as K

from .conftest import fake_model

DAY = date(2025, 1, 2)            # the trading day after the fake data's last day: in the daily grid
THROUGH = date(2024, 12, 31)


@pytest.fixture
def features(store):
    return DataPortal(store, as_of=DAY).features(on=DAY, grid="D", only_universe=False)


def test_body_follows_the_contract(features):
    body = grade_day(features, fake_model(), DAY, THROUGH, role="shadow")
    assert body["schema_version"] == 2 and body["as_of"] == "2025-01-02" and body["data_through"] == "2024-12-31"
    assert body["model_version"] == "t1" and body["role"] == "shadow" and body["universe"]["name"] == "us_top3000_adv1m"
    universe = features[features["in_universe"]]
    assert body["universe"]["size"] == len(universe)
    n = sum(body["counts"][g] for g in "SABCD")
    assert n == universe["roic"].notna().sum()
    assert {g: body["counts"][g] for g in "SABCD"} == expected_counts(n, 2)     # integer split of 10/20/40/20/10
    assert [r["ticker"] for r in body["grades"]] == sorted(universe["symbol"])
    with_rank = sorted((r for r in body["grades"] if r["rank"]), key=lambda r: r["rank"])
    assert [r["rank"] for r in with_rank] == list(range(1, n + 1))


def test_expected_counts_of_schema_2():
    assert expected_counts(250, 2) == {"S": 25, "A": 50, "B": 100, "C": 50, "D": 25}
    assert expected_counts(7, 2) == {g: sum(contract.grade_index(i, 7, 2) == k for i in range(7))
                                     for k, g in enumerate("SABCD")}
    assert expected_counts(0, 2) == {g: 0 for g in "SABCD"}


def test_outside_the_universe_is_not_in_the_body(features):
    body = grade_day(features, fake_model(), DAY, THROUGH)
    outside = set(features.loc[~features["in_universe"], "symbol"])
    assert outside and not outside & {r["ticker"] for r in body["grades"]}


def test_ungraded_get_missing_data(features):
    f = features.copy()
    f.loc[K.CLASS_B, "roic"] = np.nan
    body = grade_day(f, fake_model(), DAY, THROUGH)
    row = next(r for r in body["grades"] if r["ticker"] == "XYZ.B")      # class B share: the public ticker has a dot
    assert row == {"ticker": "XYZ.B", "grade": None, "rank": None, "percentile": None, "reason": "missing_data"}


def test_ties_are_broken_by_ticker(features):
    f = features.copy()
    f["roic"] = 1.0                                       # all tied
    body = grade_day(f, fake_model(), DAY, THROUGH)
    graded = sorted((r for r in body["grades"] if r["rank"]), key=lambda r: r["rank"])
    assert [r["ticker"] for r in graded] == sorted(r["ticker"] for r in graded)


def test_row_order_does_not_change_the_hash(features):
    a = grade_day(features, fake_model(), DAY, THROUGH)
    b = grade_day(features.sample(frac=1, random_state=3), fake_model(), DAY, THROUGH)
    assert payload_hash(a) == payload_hash(b)


def test_accepts_sid_as_a_column(features):
    a = grade_day(features, fake_model(), DAY, THROUGH)
    b = grade_day(features.reset_index(), fake_model(), DAY, THROUGH)
    assert payload_hash(a) == payload_hash(b)


def test_class_b_uses_the_dotted_symbol(features):
    body = grade_day(features, fake_model(), DAY, THROUGH)
    tickers = {r["ticker"] for r in body["grades"]}
    assert "XYZ.B" in tickers and "XYZ-B" not in tickers


def test_real_models_run_on_the_fixture(features):
    """The real models v4, v5 run directly on the fake data's feature table."""
    from quantlab import models
    for v in ("v4", "v5"):
        body = grade_day(features, models.get(v), DAY, THROUGH, role="test")
        assert body["model_version"] == v and sum(body["counts"][g] for g in "SABCD") > 0


@pytest.mark.parametrize("change, match", [
    (lambda f: f.assign(in_universe=False), "股票池是空的"),
    (lambda f: f.assign(symbol=f["symbol"].where(f.index != K.CLASS_B, "C005")), "重复"),
    (lambda f: f.assign(symbol=f["symbol"].where(f.index != K.CLASS_B, None)), "代码为空"),
    (lambda f: f.drop(columns="roic"), "不在因子表里"),
    (lambda f: f.assign(date=pd.Timestamp("2024-12-02")), "不是这一天"),
])
def test_refusals(features, change, match):
    with pytest.raises(GradeError, match=match):
        grade_day(change(features), fake_model(), DAY, THROUGH)


def test_refuses_a_reason_outside_the_contract(features):
    def score(x):
        s = x["roic"].astype(float)
        return s, {sid: "no_signal" for sid in s.index[:3]}
    with pytest.raises(GradeError, match="约定之外的原因"):
        grade_day(features, fake_model(score=score), DAY, THROUGH)


def test_refuses_sids_outside_the_universe(features):
    def score(x):
        return pd.concat([x["roic"].astype(float), pd.Series({999_999: 1.0})]), {}
    with pytest.raises(GradeError, match="股票池以外"):
        grade_day(features, fake_model(score=score), DAY, THROUGH)


# -- validate --


def _ok_body(n=2000, ungraded=100):
    """Content that passes validate: n graded, plus `ungraded` that are not."""
    sym = [f"T{i:04d}" for i in range(n + ungraded)]
    x = pd.DataFrame({"sid": range(len(sym)), "symbol": sym, "in_universe": True,
                      "roic": [float(-i) for i in range(n)] + [None] * ungraded})
    return grade_day(x, fake_model(), DAY, THROUGH)


def test_validate_passes_a_normal_body():
    assert validate(_ok_body()) == []
    assert validate(_ok_body(), previous=_ok_body()) == []


def test_validate_universe_size():
    assert "不在 1500–3500 之间" in validate(_ok_body(1000, 0))[0]
    assert "不在 1500–3500 之间" in validate(_ok_body(3600, 0))[0]


def test_validate_graded_share(monkeypatch):
    monkeypatch.setattr(daily, "MIN_FEATURE_COVERAGE", 0.0)     # this tests validate; grade_day's feature coverage minimum would stop it first
    assert any("只评上了级" in p for p in validate(_ok_body(1000, 900)))


def test_validate_duplicate_tickers():
    body = _ok_body()
    body["grades"][1]["ticker"] = body["grades"][0]["ticker"]
    assert "代码有重复" in validate(body)


def test_validate_counts_against_the_proportions():
    body = _ok_body()
    first_a = next(r for r in body["grades"] if r["grade"] == "A")
    first_a["grade"] = "S"                                 # change rows and counts together: proportions are wrong
    body["counts"]["S"] += 1
    body["counts"]["A"] -= 1
    assert any("按比例应有的" in p for p in validate(body))


def test_validate_counts_against_the_rows():
    body = _ok_body()
    body["counts"]["S"] += 1
    assert any("和内容里的行对不上" in p for p in validate(body))


def test_validate_grade_cuts():
    body = _ok_body()
    body["grade_cuts"] = [0.2, 0.4, 0.6, 0.8]
    assert any("grade_cuts" in p for p in validate(body))


def test_validate_daily_change():
    before = _ok_body()
    after = _ok_body()
    for r in after["grades"]:                              # reverse all ranks: almost everything changes grade
        if r["rank"]:
            r["rank"] = 2001 - r["rank"]
            r["grade"] = "SABCD"[contract.grade_index(r["rank"] - 1, 2000, 2)]
    assert any("换了档" in p for p in validate(after, previous=before))
    # reversed, S<->D and A<->C swap and B stays: 60% change. The short trading signal's cap is looser (set per
    # product), so the same content passes
    assert not any("换了档" in p for p in validate(after, previous=before, max_changed=0.65))
    assert daily.MAX_DAILY_CHANGED_BY_PRODUCT == {"grades": 0.4, "grades_short": 0.6}
    assert validate(after) == []


def test_validate_limits_are_module_constants(monkeypatch):
    monkeypatch.setattr(daily, "MIN_UNIVERSE", 10)
    assert validate(_ok_body(100, 0)) == []


def test_thin_feature_coverage_is_refused(features):
    """A model's features widely missing (e.g. prices and volumes not in yet): not published. The short model never
    refuses to score by itself, so only this check can stop it."""
    from quantlab import models
    x = features.copy()
    universe = x["in_universe"].fillna(False).astype(bool)
    idx = x.index[universe]
    x.loc[idx[: int(len(idx) * 0.5)], "roic"] = np.nan
    with pytest.raises(GradeError, match=r"roic 5\d%"):
        grade_day(x, models.get("v4"), DAY, THROUGH)
    grade_day(features, models.get("v4"), DAY, THROUGH)                       # unchanged: works as usual
