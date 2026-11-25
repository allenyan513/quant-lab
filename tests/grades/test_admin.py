"""版本：登记、发布（换当前版本），对着真的 Postgres（排他约束也在测试范围内）。

2026-11-25 起没有影子：set_primary / add_shadow / end_role 换成一个 release。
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
        admin.release(c, "v1", date(2026, 10, 30), "allen")
    return connect


def test_migrate_is_idempotent(pg):
    assert db.migrate(pg) == []


def test_release_switches_on_the_day(reg):
    with reg() as c:
        admin.release(c, "v2", date(2026, 11, 10), "allen", "#10 passed")
    with reg() as c:
        assert store.primary_on(c, P, date(2026, 11, 9))["model_version"] == "v1"
        assert store.primary_on(c, P, date(2026, 11, 10))["model_version"] == "v2"
        assert [r["model_version"] for r in store.on_day(c, P, date(2026, 11, 10))] == ["v2"]   # 同一天只有一个
        assert store.on_day(c, P, date(2026, 10, 29)) == []
        v1 = admin.describe(c, P)[0]["assignments"]
        assert [(a["effective_from"], a["effective_to"]) for a in v1] == [(date(2026, 10, 30), date(2026, 11, 9))]


def test_release_back_to_an_old_version(reg):
    """换回历史版本也是发布一次：一个版本可以有好几段当前。"""
    with reg() as c:
        admin.release(c, "v2", date(2026, 11, 10), "allen")
        admin.release(c, "v1", date(2026, 11, 20), "allen", "v2 不行，换回来")
    with reg() as c:
        assert store.primary_on(c, P, date(2026, 11, 15))["model_version"] == "v2"
        assert store.primary_on(c, P, date(2026, 11, 20))["model_version"] == "v1"
        assert len(admin.describe(c, P)[0]["assignments"]) == 2


def test_release_closes_old_shadows(reg):
    """2026-11-25 以前留下的、还开着的影子记录，下一次发布时也在前一天结束。"""
    with reg() as c:
        register(c, "v3", "老影子")
        store.add_assignment(c, P, "shadow", "v3", date(2026, 11, 1), "hand", "")
        admin.release(c, "v2", date(2026, 11, 10), "allen")
        assert store.open_assignments(c, P)[0]["model_version"] == "v2" and len(store.open_assignments(c, P)) == 1
        assert admin.on_day(c, P, date(2026, 11, 5)) == [
            {"model_version": "v1", "role": "primary", "schema_version": 2, "universe": "us_top3000_adv1m"}]


def test_release_trims_its_own_old_shadow(reg):
    """这个版本自己的老影子记录（sql/036 结束在迁移那天）盖过了发布日：在前一天截断，不撞"一个版本一天一个角色"。"""
    with reg() as c:
        store.add_assignment(c, P, "shadow", "v2", date(2026, 11, 1), "hand", "")
        c.execute("update grades_role_assignments set effective_to = '2026-11-24' where role = 'shadow'")
        admin.release(c, "v2", date(2026, 11, 10), "allen")
        assert [(a["role"], a["effective_to"]) for a in store.assignments(c, "v2")] == [
            ("shadow", date(2026, 11, 9)), ("primary", None)]


def test_release_refusals(reg):
    with reg() as c:
        with pytest.raises(admin.AdminError, match="已经是当前版本"):
            admin.release(c, "v1", date(2026, 11, 10), "allen")
        with pytest.raises(admin.AdminError, match="还没有登记"):
            admin.release(c, "v9", date(2026, 11, 10), "allen")
        with pytest.raises(admin.AdminError, match="之前结束"):
            admin.release(c, "v2", date(2026, 10, 30), "allen")


def test_database_refuses_two_primaries(reg):
    with pytest.raises(psycopg.errors.ExclusionViolation), reg() as c:
        store.add_assignment(c, P, "primary", "v2", date(2026, 12, 1), "hand", "")


# —— 两个策略 ——


def test_each_product_has_its_own_current_version(reg):
    with reg() as c:
        register(c, "s1", "短期占位", product="grades_short")
        admin.release(c, "s1", date(2026, 11, 1), "allen")        # 长期的 v1 不受影响
        assert store.primary_on(c, P, date(2026, 11, 3))["model_version"] == "v1"
        assert store.primary_on(c, "grades_short", date(2026, 11, 3))["model_version"] == "s1"
        assert [m["model_version"] for m in admin.describe(c, "grades_short")] == ["s1"]
        assert [m["model_version"] for m in admin.describe(c, P)] == ["v1", "v2"]
        assert admin.on_day(c, "grades_short", date(2026, 11, 3)) == [
            {"model_version": "s1", "role": "primary", "schema_version": 2, "universe": "us_top3000_adv1m"}]


def test_add_model_refusals(reg):
    with reg() as c:
        with pytest.raises(admin.AdminError, match="已经登记过"):
            register(c, "v1", "again", product="grades_short")                 # 版本号在两个策略之间也不能重复
        with pytest.raises(admin.AdminError, match="策略"):
            register(c, "x1", "?", product="grades_mid")
        with pytest.raises(admin.AdminError, match="-test"):
            register(c, "v9-test", "?")


def test_database_refuses_two_primaries_in_one_product_only(reg):
    with reg() as c:
        register(c, "s1", "短期占位", product="grades_short")
        store.add_assignment(c, "grades_short", "primary", "s1", date(2026, 10, 30), "hand", "")   # 别的策略：可以
    with pytest.raises(psycopg.errors.ExclusionViolation), reg() as c:
        register(c, "s2", "短期占位 2", product="grades_short")
        store.add_assignment(c, "grades_short", "primary", "s2", date(2026, 11, 5), "hand", "")
