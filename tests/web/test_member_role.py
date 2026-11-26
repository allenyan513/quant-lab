"""队员账号 qclab_member（2026-11-26 只有一个库）：本机后台用它连库时，页面能看，写操作回 403，
"现算一次再存回库"的接口照常返回（存不进去就算了）。在测试的临时库里真的建一个同样权限的角色。"""
from dataclasses import replace
from functools import partial

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from quantlab.core import db as db_mod
from quantlab.data import quality as q


@pytest.fixture
def member(fresh):
    """fresh 的库里建 qclab_member（权限和线上一样），返回用它连库的 world。"""
    with psycopg.connect(fresh.url, autocommit=True) as c:
        c.execute("do $$ begin if not exists (select from pg_roles where rolname = 'qclab_member') "
                  "then create role qclab_member login; end if; end $$")
        c.execute("grant usage on schema public to qclab_member")
        c.execute("grant select on all tables in schema public to qclab_member")
        c.execute("revoke all on lab_members from qclab_member")
        c.execute("grant insert, update on experiments to qclab_member")
    info = conninfo_to_dict(fresh.url)
    info.update(user="qclab_member", password="")
    url = make_conninfo(**{k: v for k, v in info.items() if v not in (None, "")})
    return replace(fresh, url=url, connect=partial(db_mod.connect, url), settings=replace(fresh.settings, database_url=url))


def test_member_can_read_pages_but_not_write(member):
    c = member.client()
    for path in ("/api/overview", "/api/products", "/api/data/reviews", "/api/data/issues"):
        assert c.get(path).status_code == 200, path
    r = c.post("/api/data/reviews", json={"kind": "cap", "sid": 5, "day": "2024-06-03", "verdict": "wrong", "note": "队员"})
    assert r.status_code == 403 and "member account" in r.json()["detail"]


def test_computed_results_are_returned_even_if_they_cannot_be_saved(fresh, member, monkeypatch):
    """可疑值：库里没有流水线存好的，就现算；队员账号存不回 data_flags，照样返回。"""
    monkeypatch.setattr(q, "REVIEW_DAYS", 10_000)
    with fresh.connect() as conn:                                     # 最高权限：清掉存好的，逼接口现算
        conn.execute("delete from data_flags")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with member.connect() as conn:
            conn.execute("insert into data_flags (kind, data_key, flags) values ('cap', 'x', '[]')")
    saved = []
    real = q.save_flags
    monkeypatch.setattr(q, "save_flags", lambda *a, **k: saved.append(1) or real(*a, **k))
    r = member.client().get("/api/data/suspects?kind=cap")
    assert r.status_code == 200 and r.json()["suspects"] and saved == [1]      # 试着存过，被拒，照样返回
    with fresh.connect() as conn:
        assert conn.execute("select count(*) n from data_flags").fetchone()["n"] == 0


def test_migration_lets_members_register_strategies(empty_pg):
    """迁移 039：库里有 qclab_member 时，它能往 strategy_registry 里加，不能改、不能删。"""
    with psycopg.connect(empty_pg, autocommit=True) as c:
        c.execute("do $$ begin if not exists (select from pg_roles where rolname = 'qclab_member') "
                  "then create role qclab_member login; end if; end $$")
    db_mod.migrate(empty_pg)
    with psycopg.connect(empty_pg) as c:
        can = {p: c.execute("select has_table_privilege('qclab_member', 'strategy_registry', %s)", (p,)).fetchone()[0]
               for p in ("insert", "update", "delete")}
    assert can == {"insert": True, "update": False, "delete": False}
