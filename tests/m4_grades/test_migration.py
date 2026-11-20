"""迁移 010：在一个只跑到 004（线上旧库的样子）、里面有旧的模型和角色记录的库上，跑 005 以后的全部迁移。
旧记录还在，product 都是 grades；同一产品同一天两个主模型被拒绝；不同产品各一个主模型可以；
不认识 product 列的旧写法照样能写。"""
import shutil
from datetime import date

import psycopg
import pytest

from quantlab.core import db
from quantlab.products.grades import admin, store


@pytest.fixture
def old_db(empty_pg, tmp_path):
    """迁移到 004 为止，再按旧服务的写法写进线上那样的记录（v1 主到 11-04，v2 主从 11-05 起，v3 影子）。"""
    old = tmp_path / "sql"
    old.mkdir()
    for p in sorted(db.SQL_DIR.glob("00[1-4]_*.sql")):
        shutil.copy(p, old / p.name)
    assert db.migrate(empty_pg, old) == [1, 2, 3, 4]
    with db.connect(empty_pg) as c:
        for v, qc in (("v1", "1"), ("v2", "2"), ("v3", "3")):
            c.execute("insert into grades_models (model_version, qc_model, schema_version, universe, description) "
                      "values (%s, %s, 2, 'qc', %s)", (v, qc, f"QC 时期的 {v}"))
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
    with pytest.raises(psycopg.errors.ExclusionViolation), db.connect(old_db) as c:     # 同一产品两个主模型
        admin.add_model(c, "v5", "grades", 2, "us_top3000_adv1m", "新主模型", "long_v5")
        store.add_assignment(c, "grades", "primary", "v5", date(2026, 11, 20), "allen", "")
    with db.connect(old_db) as c:                                                       # 不同产品：可以
        admin.add_model(c, "s1", "grades_short", 2, "us_top3000_adv1m", "短期占位", None)
        store.add_assignment(c, "grades_short", "primary", "s1", date(2026, 11, 20), "allen", "")
        assert store.primary_on(c, "grades_short", date(2026, 11, 20))["model_version"] == "s1"
    with pytest.raises(psycopg.errors.ExclusionViolation), db.connect(old_db) as c:     # 一个模型一天一个角色
        store.add_assignment(c, "grades", "shadow", "v2", date(2026, 11, 20), "allen", "")


def test_old_service_writes_still_work(old_db):
    """接管线上时如果把流量切回旧版本：旧代码不写 product、写 qc_model 的那两条 insert 照样成功。"""
    db.migrate(old_db)
    with db.connect(old_db) as c:
        c.execute("insert into grades_models (model_version, qc_model, schema_version, universe, description) "
                  "values ('v9', '9', 2, 'qc', '旧写法')")
        c.execute("insert into grades_role_assignments (role, model_version, effective_from, set_by, note) "
                  "values ('shadow', 'v9', '2026-12-01', 'allen', '')")
        assert store.model(c, "v9")["product"] == "grades"


def test_switching_primary_the_way_cutover_does(old_db):
    """接管那天的操作（M5 文档 8.1 第 10 步）：v5 从 11-20 起是主模型，v2 的主模型记录在 11-19 结束。"""
    db.migrate(old_db)
    with db.connect(old_db) as c:
        admin.add_model(c, "v5", "grades", 2, "us_top3000_adv1m", "新主模型", "long_v5")
        admin.add_model(c, "v4", "grades", 2, "us_top3000_adv1m", "新影子", "long_v4")
        admin.set_primary(c, "v5", date(2026, 11, 20), "allen")
        admin.add_shadow(c, "v4", date(2026, 11, 20), "allen")
        for v in ("v1", "v3"):
            admin.end_role(c, v, date(2026, 11, 19))
        assert [(r["model_version"], r["role"]) for r in store.on_day(c, "grades", date(2026, 11, 19))] == [
            ("v2", "primary"), ("v1", "shadow"), ("v3", "shadow")]
        assert [(r["model_version"], r["role"]) for r in store.on_day(c, "grades", date(2026, 11, 20))] == [
            ("v5", "primary"), ("v4", "shadow")]
