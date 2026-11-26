"""交接用的对账（2026-11-26）：从平台每天的结果文件（results/<策略ID>/<日期>.json）分五档，
和现在 grade_day 直接从因子表算出来的评级逐只一样。sweetvaluelab 接手后从结果文件分档，网站看到的评级不变。"""
from datetime import date

import pandas as pd

from quantlab import outputs
from quantlab.core.settings import Settings
from quantlab.data.portal import DataPortal
from quantlab.sweetvaluelab import daily
from quantlab.sweetvaluelab.contracts import grades as contract

DAY = date(2025, 1, 2)


def grades_from_result(body: dict, schema: int = 2) -> pd.DataFrame:
    """结果文件 → contract.assign 的输出：up 的 magnitude 就是分数。接手的一方照这个写。"""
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
