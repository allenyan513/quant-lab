"""Reconciliation for the handover (2026-11-26): grading the platform's daily results files
(results/<strategy ID>/<date>.json) into five grades matches, stock by stock, what grade_day computes directly from the
feature table today. Once sweetvaluelab grades from the results files, the grades the website shows don't change."""
from datetime import date

import pandas as pd

from quantlab import outputs
from quantlab.core.settings import Settings
from quantlab.data.portal import DataPortal
from quantlab.sweetvaluelab import daily
from quantlab.sweetvaluelab.contracts import grades as contract

DAY = date(2025, 1, 2)


def grades_from_result(body: dict, schema: int = 2) -> pd.DataFrame:
    """Results file -> contract.assign output: the magnitude of up is the score. The receiving side writes it like
    this."""
    up = [i for i in body["insights"] if i["direction"] == "up"]
    return contract.assign(pd.Series({i["symbol"]: i["magnitude"] for i in up}, dtype="float64"), schema=schema)


def test_grades_from_the_result_file_match_grade_day(fresh_store):
    from quantlab.models import long_v5

    strategy = next(s for s in outputs.live_strategies() if s.id == "long_12m")
    assert strategy.version == long_v5.VERSION
    outputs.produce(Settings(data_root=fresh_store.root), fresh_store, strategy, DAY)
    body = outputs.read(fresh_store.root, "long_12m", DAY)

    features = DataPortal(fresh_store, DAY).features(on=DAY, grid="D", only_universe=False)
    want = daily.grade_day(features, long_v5, DAY, features["known_date"].iloc[0].date())
    assert body["data_through"] == want["data_through"]
    got = grades_from_result(body)
    graded = {r["ticker"]: (r["rank"], r["grade"]) for r in want["grades"] if r["grade"]}
    assert {t: (int(r["rank"]), r["grade"]) for t, r in got.iterrows()} == graded
    ungraded = {r["ticker"]: r["reason"] for r in want["grades"] if not r["grade"]}
    assert {i["symbol"]: i["tag"] for i in body["insights"] if i["direction"] == "flat"} == ungraded
