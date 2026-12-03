"""scripts/check_files.py (the rules about which files a branch may change) on made-up diffs, and over the real sql/ folder."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_files", ROOT / "scripts" / "check_files.py")
cf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cf)

BASE = ["sql/001_init.sql", "sql/047_feature_coverage.sql", "sql/048_member_no_lab_members.sql", "web/src/app.tsx"]
GUARDED = ("do $$ begin\n  if exists (select from pg_roles where rolname = 'qclab_member') then\n"
           "    grant insert on t to qclab_member;\n  end if;\nend $$;\n")


def run(changes, files=None):
    files = files or {}
    return cf.problems(changes, BASE, lambda p: files[p])


def test_a_clean_branch_passes():
    assert run([("M", "web/src/app.tsx", None), ("A", "sql/049_new_table.sql", None)],
               {"sql/049_new_table.sql": "create table t (id int);\n" + GUARDED}) == []


def test_existing_migrations_never_change():
    got = run([("M", "sql/047_feature_coverage.sql", None), ("D", "sql/001_init.sql", None),
               ("R100", "sql/049_renamed.sql", "sql/048_member_no_lab_members.sql")],
              {"sql/049_renamed.sql": "select 1;"})
    assert [g.split(":")[0] for g in got] == ["sql/047_feature_coverage.sql", "sql/001_init.sql",
                                              "sql/048_member_no_lab_members.sql"], got
    assert "edited" in got[0] and "deleted" in got[1] and "renamed" in got[2]


def test_new_migrations_number_on_from_the_highest():
    ok = {"sql/049_a.sql": "select 1;", "sql/050_b.sql": "select 1;"}
    assert run([("A", p, None) for p in ok], ok) == []
    gap = {"sql/051_a.sql": "select 1;"}
    assert "the next migration number is 049" in run([("A", "sql/051_a.sql", None)], gap)[0]
    same = {"sql/048_again.sql": "select 1;"}
    assert "049" in run([("A", "sql/048_again.sql", None)], same)[0]
    assert "NNN_what_it_does" in run([("A", "sql/49-Bad.sql", None)], {"sql/49-Bad.sql": ""})[0]


def test_member_grants_sit_inside_the_role_guard():
    bare = {"sql/049_a.sql": "create table t (id int);\ngrant insert on t to qclab_member;\n"}
    assert "pg_roles guard" in run([("A", "sql/049_a.sql", None)], bare)[0]
    commented = {"sql/049_a.sql": "-- grant insert on t to qclab_member, inside the guard below\n" + GUARDED}
    assert run([("A", "sql/049_a.sql", None)], commented) == []


def test_dropping_data_needs_an_irreversible_line():
    for sql in ("drop table t;", "alter table t drop column c;", "alter table t drop c;", "delete from t;", "truncate t;"):
        got = run([("A", "sql/049_a.sql", None)], {"sql/049_a.sql": sql})
        assert len(got) == 1 and "Irreversible" in got[0], (sql, got)
        assert run([("A", "sql/049_a.sql", None)], {"sql/049_a.sql": "-- Irreversible: t's rows\n" + sql}) == []
    for sql in ("alter table t drop constraint k;", "alter table t alter column c drop not null;",
                "create table u (id int references t on delete cascade);", "drop index i;"):
        assert run([("A", "sql/049_a.sql", None)], {"sql/049_a.sql": sql}) == [], sql


def test_the_design_system_is_not_changed():
    got = run([("M", "web/src/design/ui.tsx", None), ("A", "web/src/design/new.tsx", None)])
    assert len(got) == 2 and all("rule 7" in g for g in got)


def test_past_migrations_that_dropped_data_are_the_ones_it_would_flag():
    """Over the real sql/ folder, as if each file were new: only the three that dropped tables or columns are flagged
    (they predate the rule), so the rule is neither blind nor noisy."""
    flagged = []
    for p in sorted((ROOT / "sql").glob("*.sql")):
        rel = p.relative_to(ROOT).as_posix()
        got = cf.problems([("A", rel, None)], [], lambda _, p=p: p.read_text(encoding="utf-8"))
        flagged += [rel for g in got if "Irreversible" in g or "pg_roles" in g]
    assert flagged == ["sql/003_drop_pushed_at.sql", "sql/041_drop_grades.sql", "sql/046_drop_strategy_registry.sql"]
