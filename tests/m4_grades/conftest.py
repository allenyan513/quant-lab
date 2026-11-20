"""M4 的测试辅助：登记模型、直接发布一天、假模型。数据库和假数据目录的夹具在 tests/conftest.py（M0）。

publish_day 代替了旧测试里"假 QC + 跑完一天的状态机"那一套：旧的 batch_lines 造出来的内容（T001..T250 按名次、
ZZZ 找不到、YYY 缺数据）在这里用同一个 grades.py 直接造，再走真的 runs.start + publish。
"""
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from quantlab.contracts import grades as contract
from quantlab.core import runs
from quantlab.data import calendar
from quantlab.products.grades import admin, daily
from quantlab.products.grades.publish import publish

D = date(2026, 11, 3)          # 星期二
D0 = date(2026, 11, 2)
UNIVERSE = "us_top3000_adv1m"


def register(conn, model_version, description, product="grades", model_file=None):
    """旧测试里的 admin.add_model(c, "v1", "1", 2, "qc", "ROIC")：schema 2，换成契约 K8 的参数。"""
    admin.add_model(conn, model_version, product, 2, UNIVERSE, description, model_file)


def body_for(as_of, model_version="v1", ranks=None, reasons=None, role=None, schema=2, data_through=None,
             generated_at=datetime(2026, 11, 3, 13, 20, tzinfo=UTC)):
    """旧 conftest.batch_lines 对应的内容：同样的名次、同样的未评级原因、同样用 grades.py 生成。"""
    ranks = ranks if ranks is not None else {f"T{i:03d}": i for i in range(1, 251)}
    reasons = reasons if reasons is not None else {"ZZZ": "not_found", "YYY": "missing_data"}
    graded = contract.assign(pd.Series({t: -float(r) for t, r in ranks.items()}, dtype=float), schema=schema)
    return contract.payload(as_of, data_through or calendar.prev_session(as_of), model_version, UNIVERSE,
                            list(ranks) + list(reasons), graded, reasons, generated_at=generated_at, schema=schema,
                            role=role)


def publish_day(connect, as_of, model_version, role, product="grades", **kw):
    """记一条运行记录并发布一天。返回 publish 的结果。"""
    body = body_for(as_of, model_version, role=role, **kw)
    with connect() as conn:
        run_id, _ = runs.start(conn, product, as_of, model_version, role, code_version="test")
        return publish(conn, product, body, run_id)


def fake_model(version="t1", factor="roic", product="grades", features=None, score=None):
    """一个符合契约 K7 的假模型：按一个因子打分，算不出的记 missing_data。"""
    def by_factor(x):
        s = x[factor].astype("float64")
        return s, {sid: "missing_data" for sid in s.index[s.isna()]}

    return SimpleNamespace(VERSION=version, PRODUCT=product, SCHEMA=2, UNIVERSE=UNIVERSE,
                           FEATURES=features or [factor], DESCRIPTION=f"假模型：按 {factor} 打分", score=score or by_factor)


@pytest.fixture
def small_limits(monkeypatch):
    """假数据的股票池只有几十只：把 validate 的股票池下限放到 1。"""
    monkeypatch.setattr(daily, "MIN_UNIVERSE", 1)
