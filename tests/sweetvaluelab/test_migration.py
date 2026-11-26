"""Migration 010: on a database migrated only to 004 (what the old production database looked like) holding old model
and role records, run every migration from 005 on. Old records survive with product grades; two primary models for
the same product on the same day are refused; one primary per different product is fine; old writes that don't know
the product column still work."""
import shutil
from datetime import date

import psycopg
import pytest

from quantlab.core import db
from quantlab.sweetvaluelab import admin, store


@pytest.fixture
def old_db(empty_pg, tmp_path):
    """Migrate up to 004, then write production-like records the old service's way (v1 primary until 11-04, v2
    primary from 11-05, v3 shadow)."""
    old = tmp_path / "sql"
    old.mkdir()
    for p in sorted(db.SQL_DIR.glob("00[1-4]_*.sql")):
        shutil.copy(p, old / p.name)
    assert db.migrate(empty_pg, old) == [1, 2, 3, 4]
    with db.connect(empty_pg) as c:
        for v, qc in (("v1", "1"), ("v2", "2"), ("v3", "3")):
            c.execute("insert into grades_models (model_version, qc_model, schema_version, universe, description) "
                      "values (%s, %s, 2, 'qc', %s)", (v, qc, f"QC-era {v}"))
        for role, v, first, last in (("primary", "v1", "2026-10-30", "2026-11-04"), ("primary", "v2", "2026-11-05", None),
                                     ("shadow", "v1", "2026-11-05", None), ("shadow", "v3", "2026-11-10", None)):
            c.execute("insert into grades_role_assignments (role, model_version, effective_from, effective_to, set_by) "
                      "values (%s, %s, %s, %s, 'allen')", (role, v, first, last))
        c.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, qc_project_id) "
                  "values (gen_random_uuid(), 'grades', '2026-11-19', 'v3', 'shadow', 'running', 1, 123)")
    return empty_pg


def test_old_records_survive(old_db):
    applied = db.migrate(old_db)
    assert 5 in applied and 10 in applied
    with db.connect(old_db) as c:
        assert [(m["model_version"], m["product"], m["qc_model"], m["model_file"]) for m in store.models(c)] == [
            ("v1", "grades", "1", None), ("v2", "grades", "2", None), ("v3", "grades", "3", None)]
        assert {a["product"] for a in store.assignments(c)} == {"grades"} and len(store.assignments(c)) == 4
        assert [(r["model_version"], r["role"]) for r in store.on_day(c, "grades", date(2026, 11, 19))] == [
            ("v2", "primary"), ("v1", "shadow"), ("v3", "shadow")]
        assert c.execute("select qc_project_id from job_runs").fetchone()["qc_project_id"] == 123
        names = {r["conname"] for r in c.execute(
            "select conname from pg_constraint where conrelid = 'grades_role_assignments'::regclass and contype = 'x'")}
    assert names == {"grades_one_primary_per_product", "grades_one_role_per_model"}


def test_new_constraints(old_db):
    db.migrate(old_db)
    with pytest.raises(psycopg.errors.ExclusionViolation), db.connect(old_db) as c:     # two primary models for one product
        admin.add_model(c, "v5", "grades", 2, "us_top3000_adv1m", "new primary model", "long_v5")
        store.add_assignment(c, "grades", "primary", "v5", date(2026, 11, 20), "allen", "")
    with db.connect(old_db) as c:                                                       # different products: fine
        admin.add_model(c, "s1", "grades_short", 2, "us_top3000_adv1m", "short placeholder", None)
        store.add_assignment(c, "grades_short", "primary", "s1", date(2026, 11, 20), "allen", "")
        assert store.primary_on(c, "grades_short", date(2026, 11, 20))["model_version"] == "s1"
    with pytest.raises(psycopg.errors.ExclusionViolation), db.connect(old_db) as c:     # one role per model per day
        store.add_assignment(c, "grades", "shadow", "v2", date(2026, 11, 20), "allen", "")


def test_old_service_writes_still_work(old_db):
    """If traffic is switched back to the old version during takeover: the old code's two inserts that write
    qc_model and not product still succeed."""
    db.migrate(old_db)
    with db.connect(old_db) as c:
        c.execute("insert into grades_models (model_version, qc_model, schema_version, universe, description) "
                  "values ('v9', '9', 2, 'qc', 'old style')")
        c.execute("insert into grades_role_assignments (role, model_version, effective_from, set_by, note) "
                  "values ('shadow', 'v9', '2026-12-01', 'allen', '')")
        assert store.model(c, "v9")["product"] == "grades"


def test_036_closes_open_shadows_then_release(old_db):
    """036: shadows still open end the day before the migration day (old records stay); then releasing v5 ends the
    previous current version v2 the day before."""
    db.migrate(old_db)
    with db.connect(old_db) as c:
        assert [(a["model_version"], a["role"]) for a in store.open_assignments(c, "grades")] == [("v2", "primary")]
        closed = [a for a in store.assignments(c) if a["role"] == "shadow"]
        assert len(closed) == 2 and all(a["effective_to"] >= a["effective_from"] for a in closed)
        admin.add_model(c, "v5", "grades", 2, "us_top3000_adv1m", "new version", "long_v5")
        admin.release(c, "v5", date(2026, 11, 20), "allen")
        assert store.primary_on(c, "grades", date(2026, 11, 19))["model_version"] == "v2"
        assert store.primary_on(c, "grades", date(2026, 11, 20))["model_version"] == "v5"
