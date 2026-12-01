"""The member account qclab_member (only one database since 2026-11-26): when the local console connects with it, pages can be viewed, writes return 403,
and endpoints that "compute once and store back" still return normally (if it cannot be stored, fine). A role with the same privileges is really created in the test's temporary database."""
from dataclasses import replace
from functools import partial

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from quantlab.core import db as db_mod
from quantlab.data import quality as q


@pytest.fixture
def member(fresh):
    """Create qclab_member in the fresh database (same privileges as online) and return a world that connects with it."""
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
    for path in ("/api/overview", "/api/team/strategies", "/api/data/reviews", "/api/data/issues"):
        assert c.get(path).status_code == 200, path
    r = c.post("/api/data/reviews", json={"kind": "cap", "sid": 5, "day": "2024-06-03", "verdict": "wrong", "note": "member"})
    assert r.status_code == 403 and "member account" in r.json()["detail"]


def test_computed_results_are_returned_even_if_they_cannot_be_saved(fresh, member, monkeypatch):
    """Suspicious values: if the pipeline stored none in the database, compute them; the member account cannot store them back into data_flags but still returns them."""
    monkeypatch.setattr(q, "REVIEW_DAYS", 10_000)
    with fresh.connect() as conn:                                     # highest privilege: clear what was stored to force the endpoint to compute
        conn.execute("delete from data_flags")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with member.connect() as conn:
            conn.execute("insert into data_flags (kind, data_key, flags) values ('cap', 'x', '[]')")
    saved = []
    real = q.save_flags
    monkeypatch.setattr(q, "save_flags", lambda *a, **k: saved.append(1) or real(*a, **k))
    r = member.client().get("/api/data/suspects?kind=cap")
    assert r.status_code == 200 and r.json()["suspects"] and saved == [1]      # tried to store, was refused, still returned
    with fresh.connect() as conn:
        assert conn.execute("select count(*) n from data_flags").fetchone()["n"] == 0


def test_migration_lets_members_record_backtests(empty_pg):
    """Laptops record their backtests as qclab_member: it can add and update experiments (043) and add equity curves (040), but not delete;
    the strategy registry is gone (046: strategies are folders)."""
    with psycopg.connect(empty_pg, autocommit=True) as c:
        c.execute("do $$ begin if not exists (select from pg_roles where rolname = 'qclab_member') "
                  "then create role qclab_member login; end if; end $$")
    db_mod.migrate(empty_pg)
    with psycopg.connect(empty_pg) as c:
        can = {(t, p): c.execute("select has_table_privilege('qclab_member', %s, %s)", (t, p)).fetchone()[0]
               for t in ("experiments", "backtest_curves") for p in ("insert", "update", "delete")}
        gone = c.execute("select to_regclass('strategy_registry') is null and to_regclass('strategy_code') is null").fetchone()[0]
    assert can == {("experiments", "insert"): True, ("experiments", "update"): True, ("experiments", "delete"): False,
                   ("backtest_curves", "insert"): True, ("backtest_curves", "update"): False, ("backtest_curves", "delete"): False}
    assert gone


def test_migration_keeps_the_member_list_from_members(empty_pg):
    """048: even if qclab_member was granted select on every table (as production's default privileges do), it can't read lab_members."""
    with psycopg.connect(empty_pg, autocommit=True) as c:
        c.execute("do $$ begin if not exists (select from pg_roles where rolname = 'qclab_member') "
                  "then create role qclab_member login; end if; end $$")
    db_mod.migrate(empty_pg)
    with psycopg.connect(empty_pg, autocommit=True) as c:
        c.execute("grant select on all tables in schema public to qclab_member")
        c.execute(db_mod.SQL_DIR.joinpath("048_member_no_lab_members.sql").read_text())
        can = {t: c.execute("select has_table_privilege('qclab_member', %s, 'select')", (t,)).fetchone()[0]
               for t in ("lab_members", "experiments")}
    assert can == {"lab_members": False, "experiments": True}
