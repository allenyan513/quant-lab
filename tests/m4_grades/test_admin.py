"""模型登记，对着真的 Postgres（排他约束也在测试范围内）。

从 legends/qc-lab/tests/test_admin.py 搬来，断言不改；只改了导入路径和登记模型的辅助函数（add_model 换成契约 K8 的参数），
store 的函数多了 product 参数。后面加了产品相关的用例。
"""
from datetime import date

import psycopg
import pytest

from quantlab.core import db
from quantlab.products.grades import admin, store

from .conftest import register

P = "grades"


@pytest.fixture
def reg(connect):
    with connect() as c:
        register(c, "v1", "ROIC")
        register(c, "v2", "ROIC + earnings yield")
        admin.set_primary(c, "v1", date(2026, 10, 30), "allen")
        admin.add_shadow(c, "v2", date(2026, 10, 30), "allen")
    return connect


def test_migrate_is_idempotent(pg):
    assert db.migrate(pg) == []


def test_on_day_primary_first(reg):
    with reg() as c:
        assert [(r["model_version"], r["role"]) for r in store.on_day(c, P, date(2026, 11, 3))] == [("v1", "primary"), ("v2", "shadow")]
        assert store.on_day(c, P, date(2026, 10, 29)) == []


def test_set_primary_switches_on_the_day(reg):
    with reg() as c:
        admin.set_primary(c, "v2", date(2026, 11, 10), "allen", "#10 passed")
    with reg() as c:
        assert store.primary_on(c, P, date(2026, 11, 9))["model_version"] == "v1"
        assert store.primary_on(c, P, date(2026, 11, 10))["model_version"] == "v2"
        assert [r["model_version"] for r in store.on_day(c, P, date(2026, 11, 10))] == ["v2"]   # v1 之后没有角色
        assert [r["role"] for r in store.on_day(c, P, date(2026, 11, 9))] == ["primary", "shadow"]


def test_registry_refusals(reg):
    with reg() as c:
        with pytest.raises(admin.AdminError, match="已经是主模型"):
            admin.set_primary(c, "v1", date(2026, 11, 10), "allen")
        with pytest.raises(admin.AdminError, match="已经是 shadow"):
            admin.add_shadow(c, "v2", date(2026, 11, 10), "allen")
        with pytest.raises(admin.AdminError, match="还没有登记"):
            admin.set_primary(c, "v9", date(2026, 11, 10), "allen")
        with pytest.raises(admin.AdminError, match="之前结束"):
            admin.set_primary(c, "v2", date(2026, 10, 30), "allen")


def test_database_refuses_two_primaries(reg):
    with pytest.raises(psycopg.errors.ExclusionViolation), reg() as c:
        store.add_assignment(c, P, "primary", "v2", date(2026, 12, 1), "hand", "")


def test_end_role(reg):
    with reg() as c:
        admin.end_role(c, "v2", date(2026, 11, 30))
    with reg() as c:
        assert [r["model_version"] for r in store.on_day(c, P, date(2026, 12, 1))] == ["v1"]
        assert len(admin.describe(c)[1]["assignments"]) == 1


# —— 新加的：两个产品 ——


def test_each_product_has_its_own_primary(reg):
    with reg() as c:
        register(c, "s1", "短期占位", product="grades_short")
        admin.set_primary(c, "s1", date(2026, 11, 1), "allen")        # 长期的 v1 不受影响
        assert store.primary_on(c, P, date(2026, 11, 3))["model_version"] == "v1"
        assert store.primary_on(c, "grades_short", date(2026, 11, 3))["model_version"] == "s1"
        assert [m["model_version"] for m in admin.describe(c, "grades_short")] == ["s1"]
        assert [m["model_version"] for m in admin.describe(c, P)] == ["v1", "v2"]
        assert admin.on_day(c, "grades_short", date(2026, 11, 3)) == [
            {"model_version": "s1", "role": "primary", "schema_version": 2, "universe": "us_top3000_adv1m"}]


def test_add_model_refusals(reg):
    with reg() as c:
        with pytest.raises(admin.AdminError, match="已经登记过"):
            register(c, "v1", "again", product="grades_short")                 # 版本号在两个产品之间也不能重复
        with pytest.raises(admin.AdminError, match="产品"):
            register(c, "x1", "?", product="grades_mid")
        with pytest.raises(admin.AdminError, match="-test"):
            register(c, "v9-test", "?")


def test_database_refuses_two_primaries_in_one_product_only(reg):
    with reg() as c:
        register(c, "s1", "短期占位", product="grades_short")
        store.add_assignment(c, "grades_short", "primary", "s1", date(2026, 10, 30), "hand", "")   # 别的产品：可以
    with pytest.raises(psycopg.errors.ExclusionViolation), reg() as c:
        register(c, "s2", "短期占位 2", product="grades_short")
        store.add_assignment(c, "grades_short", "primary", "s2", date(2026, 11, 5), "hand", "")
