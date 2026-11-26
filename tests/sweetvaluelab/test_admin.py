"""Versions: register, release (switch the current version), against a real Postgres (the exclusion constraint is
tested too).

No shadows since 2026-11-25: set_primary / add_shadow / end_role became a single release.
"""
from datetime import date

import psycopg
import pytest

from quantlab.core import db
from quantlab.sweetvaluelab import admin, store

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
        assert [r["model_version"] for r in store.on_day(c, P, date(2026, 11, 10))] == ["v2"]   # only one on the same day
        assert store.on_day(c, P, date(2026, 10, 29)) == []
        v1 = admin.describe(c, P)[0]["assignments"]
        assert [(a["effective_from"], a["effective_to"]) for a in v1] == [(date(2026, 10, 30), date(2026, 11, 9))]


def test_release_back_to_an_old_version(reg):
    """Switching back to a past version is also one release: a version can be current for several periods."""
    with reg() as c:
        admin.release(c, "v2", date(2026, 11, 10), "allen")
        admin.release(c, "v1", date(2026, 11, 20), "allen", "v2 no good, switching back")
    with reg() as c:
        assert store.primary_on(c, P, date(2026, 11, 15))["model_version"] == "v2"
        assert store.primary_on(c, P, date(2026, 11, 20))["model_version"] == "v1"
        assert len(admin.describe(c, P)[0]["assignments"]) == 2


def test_release_closes_old_shadows(reg):
    """Shadow records left from before 2026-11-25 and still open also end the day before the next release."""
    with reg() as c:
        register(c, "v3", "old shadow")
        store.add_assignment(c, P, "shadow", "v3", date(2026, 11, 1), "hand", "")
        admin.release(c, "v2", date(2026, 11, 10), "allen")
        assert store.open_assignments(c, P)[0]["model_version"] == "v2" and len(store.open_assignments(c, P)) == 1
        assert admin.on_day(c, P, date(2026, 11, 5)) == [
            {"model_version": "v1", "role": "primary", "schema_version": 2, "universe": "us_top3000_adv1m"}]


def test_release_trims_its_own_old_shadow(reg):
    """This version's own old shadow record (sql/036 ended it on the migration day) reaches past the release day:
    cut it off the day before, so it doesn't clash with "one role per version per day"."""
    with reg() as c:
        store.add_assignment(c, P, "shadow", "v2", date(2026, 11, 1), "hand", "")
        c.execute("update grades_role_assignments set effective_to = '2026-11-24' where role = 'shadow'")
        admin.release(c, "v2", date(2026, 11, 10), "allen")
        assert [(a["role"], a["effective_to"]) for a in store.assignments(c, "v2")] == [
            ("shadow", date(2026, 11, 9)), ("primary", None)]


def test_release_refusals(reg):
    with reg() as c:
        with pytest.raises(admin.AdminError, match="already the current version"):
            admin.release(c, "v1", date(2026, 11, 10), "allen")
        with pytest.raises(admin.AdminError, match="is not registered"):
            admin.release(c, "v9", date(2026, 11, 10), "allen")
        with pytest.raises(admin.AdminError, match="cannot end before"):
            admin.release(c, "v2", date(2026, 10, 30), "allen")


def test_database_refuses_two_primaries(reg):
    with pytest.raises(psycopg.errors.ExclusionViolation), reg() as c:
        store.add_assignment(c, P, "primary", "v2", date(2026, 12, 1), "hand", "")


# -- two strategies --


def test_each_product_has_its_own_current_version(reg):
    with reg() as c:
        register(c, "s1", "short placeholder", product="grades_short")
        admin.release(c, "s1", date(2026, 11, 1), "allen")        # the long v1 is unaffected
        assert store.primary_on(c, P, date(2026, 11, 3))["model_version"] == "v1"
        assert store.primary_on(c, "grades_short", date(2026, 11, 3))["model_version"] == "s1"
        assert [m["model_version"] for m in admin.describe(c, "grades_short")] == ["s1"]
        assert [m["model_version"] for m in admin.describe(c, P)] == ["v1", "v2"]
        assert admin.on_day(c, "grades_short", date(2026, 11, 3)) == [
            {"model_version": "s1", "role": "primary", "schema_version": 2, "universe": "us_top3000_adv1m"}]


def test_add_model_refusals(reg):
    with reg() as c:
        with pytest.raises(admin.AdminError, match="already registered"):
            register(c, "v1", "again", product="grades_short")                 # version numbers can't repeat across strategies either
        with pytest.raises(admin.AdminError, match="strategy"):
            register(c, "x1", "?", product="grades_mid")
        with pytest.raises(admin.AdminError, match="-test"):
            register(c, "v9-test", "?")


def test_database_refuses_two_primaries_in_one_product_only(reg):
    with reg() as c:
        register(c, "s1", "short placeholder", product="grades_short")
        store.add_assignment(c, "grades_short", "primary", "s1", date(2026, 10, 30), "hand", "")   # another strategy: fine
    with pytest.raises(psycopg.errors.ExclusionViolation), reg() as c:
        register(c, "s2", "short placeholder 2", product="grades_short")
        store.add_assignment(c, "grades_short", "primary", "s2", date(2026, 11, 5), "hand", "")
