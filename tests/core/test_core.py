"""Configuration, table schemas, database migrations and locks, run records, the command-line dispatcher."""
import threading
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from quantlab import cli
from quantlab.core import db, runs, settings
from quantlab.core.errors import ConfigError, DataCheckFailed, NotSupported, SchemaError
from quantlab.data.schemas import FEATURE_BASE, STATEMENT_ITEMS, TABLES

D = date(2026, 11, 20)


# -- configuration --

def test_settings_defaults_and_overrides():
    s = settings.load({})
    assert s.data_root == settings.REPO / "data" and s.database_url is None and s.api_token is None
    assert (s.fmp_rate, s.fmp_budget_gb) == (120, 10.0)
    assert s.data_origin is None and s.code_version
    s = settings.load({"QUANTLAB_DATA": "/data", "QCLAB_DATABASE_URL": "postgres://x",
                       "QCLAB_API_TOKEN": "t", "FMP_API_KEY": "k", "QUANTLAB_FMP_RATE": "300",
                       "QUANTLAB_CODE_VERSION": "abc1234"})
    assert s == settings.Settings(data_root=Path("/data"), database_url="postgres://x", api_token="t", fmp_api_key="k", fmp_rate=300,
                                  code_version="abc1234")
    assert s.db_url() == "postgres://x"
    with pytest.raises(ConfigError, match="QCLAB_DATABASE_URL"):
        settings.load({}).db_url()


# -- table schemas --

def test_every_table_has_a_sane_spec():
    for name, spec in TABLES.items():
        assert spec.name == name and set(spec.key) <= set(spec.columns)
        # calendar is the clock; quarantine and wrong_values are not dated data but lists every read leaves out
        # (quarantine.py; values a reviewer judged wrong, quality.wrong_values)
        assert name in ("calendar", "quarantine", "wrong_values") or "known_date" in spec.columns
        assert spec.date_col is None or spec.date_col in spec.columns
        assert not spec.by_year or spec.date_col
        assert list(spec.empty().columns) == list(spec.columns)
    assert set(STATEMENT_ITEMS) <= set(TABLES["statements"].columns)
    assert FEATURE_BASE == list(TABLES["features"].columns)
    assert not TABLES["delistings"].visible and TABLES["features"].open_columns


def test_arrow_accepts_the_usual_python_types():
    df = pd.DataFrame({"sid": [1.0, 2.0], "date": [date(2024, 1, 2), "2024-01-03"], "ratio": [4, 0.1],
                       "known_date": pd.to_datetime(["2024-01-02", "2024-01-03"])})
    t = TABLES["splits"].arrow(df)
    assert [str(f.type) for f in t.schema] == ["int32", "date32[day]", "double", "date32[day]"]
    assert t["ratio"].to_pylist() == [4.0, 0.1]


@pytest.mark.parametrize("change, why", [
    (lambda d: d.assign(sid=[1, None]), "primary key column sid has nulls"),
    (lambda d: d.assign(sid=[1.5, 2]), "sid"),
    (lambda d: d.assign(date=["not a date", "2024-01-03"]), "date"),
])
def test_arrow_refuses_bad_values(change, why):
    df = pd.DataFrame({"sid": [1, 2], "date": ["2024-01-02", "2024-01-03"], "ratio": [4.0, 0.1],
                       "known_date": ["2024-01-02", "2024-01-03"]})
    with pytest.raises(SchemaError, match=why):
        TABLES["splits"].arrow(change(df))


def test_error_messages_are_chinese_and_specific():
    assert "set_holdings is part of the tier-2 API (orders and portfolio)" in str(NotSupported("set_holdings", 2))
    assert "tier-3" in str(NotSupported("add_option", 3))

    class Check:
        def __init__(self, level, ok, detail):
            self.level, self.ok, self.detail = level, ok, detail

    e = DataCheckFailed([Check("warn", False, "warning"), Check("block", False, "SPY has no price today"), Check("block", True, "")])
    assert str(e) == "1 blocking check(s) failed: SPY has no price today" and len(e.checks) == 3


# -- migrations and locks --

def test_pending_lists_what_migrate_would_run(empty_pg):
    every = [v for v, _ in db.migrations()]
    with db.connect(empty_pg) as conn:
        assert db.pending(conn) == every                 # no schema_migrations table yet
    db.migrate(empty_pg)
    with db.connect(empty_pg) as conn:
        assert db.pending(conn) == []
        conn.execute("delete from schema_migrations where version = %s", (every[-1],))
        assert db.pending(conn) == [every[-1]]


def test_ql_db_status_and_migrate(empty_pg, tmp_path, capsys):
    from argparse import Namespace

    from quantlab.cli.db import _db_migrate, _db_status
    from quantlab.core.settings import Settings
    s = Settings(data_root=tmp_path, database_url=empty_pg)
    assert _db_status(Namespace(), s) == 0 and "not run yet: [1, 2" in capsys.readouterr().out
    assert _db_migrate(Namespace(), s) == 0 and "ran [1, 2" in capsys.readouterr().out
    assert _db_migrate(Namespace(), s) == 0 and "nothing to run" in capsys.readouterr().out
    assert _db_status(Namespace(), s) == 0 and "all migrations have run" in capsys.readouterr().out


def test_migrate_from_scratch_then_nothing_left(empty_pg):
    # more migrations will be added later, so not all numbers are hard-coded:
    # on an empty database all migrations in sql/ run, with 001-005 first
    applied = db.migrate(empty_pg)
    assert applied == [v for v, _ in db.migrations()] and applied[:5] == [1, 2, 3, 4, 5]
    assert db.migrate(empty_pg) == []
    with db.connect(empty_pg) as conn:
        cols = {r["column_name"]: r["is_nullable"] for r in conn.execute(
            "select column_name, is_nullable from information_schema.columns where table_name = 'job_runs'")}
    assert "code_version" in cols and "data_version" in cols
    assert not {"payload", "published_seq", "qc_project_id", "counts"} & set(cols)          # dropped by 041
    with db.connect(empty_pg) as conn:
        tables = {r["table_name"] for r in conn.execute(
            "select table_name from information_schema.tables where table_schema = 'public'")}
    assert not {"grades_rows", "grades_models", "grades_role_assignments", "version_scores", "company_snapshots"} & tables


def test_migrate_applies_a_lower_number_that_arrives_later(empty_pg, tmp_path):
    """Two branches merge one after the other: if the larger number merged first, the smaller number merged later still has to run."""
    (tmp_path / "010_a.sql").write_text("create table a (x int);")
    assert db.migrate(empty_pg, tmp_path) == [10]
    (tmp_path / "005_b.sql").write_text("create table b (x int);")
    (tmp_path / "020_c.sql").write_text("create table c (x int);")
    assert db.migrate(empty_pg, tmp_path) == [5, 20]


def test_migration_file_names_are_checked(tmp_path):
    (tmp_path / "001_a.sql").write_text("select 1")
    (tmp_path / "1_b.sql").write_text("select 1")
    with pytest.raises(ValueError, match="share a number"):
        db.migrations(tmp_path)
    (tmp_path / "1_b.sql").rename(tmp_path / "x_b.sql")
    with pytest.raises(ValueError, match=r"NNN_name\.sql"):
        db.migrations(tmp_path)


def test_005_keeps_old_rows(empty_pg, tmp_path):
    """On a database that ran only to 004 and has QC-era records, run 005: old records unchanged, the two new columns empty."""
    for p in sorted(db.SQL_DIR.glob("00[1-4]_*.sql")):
        (tmp_path / p.name).write_text(p.read_text())
    assert db.migrate(empty_pg, tmp_path) == [1, 2, 3, 4]
    with db.connect(empty_pg) as conn:
        conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, qc_project_id, "
                     "error_kind) values (gen_random_uuid(), 'grades', %s, 'v2', 'primary', 'failed', 1, 38646003, 'node_busy')", (D,))
    for p in sorted(db.SQL_DIR.glob("0[0-4]*_*.sql")):
        if int(p.name[:3]) <= 40:
            (tmp_path / p.name).write_text(p.read_text())
    assert db.migrate(empty_pg, tmp_path) == [v for v, _ in db.migrations() if 5 <= v <= 40]
    with db.connect(empty_pg) as conn:
        row = conn.execute("select * from job_runs").fetchone()
    assert (row["qc_project_id"], row["error_kind"], row["code_version"], row["data_version"]) == (38646003, "node_busy", None, None)


def test_041_drops_the_grade_runs_and_keeps_the_pipeline_runs(empty_pg, tmp_path):
    """On a database at 040 with a published grade run, a QC-era run and a data run: 041 keeps only the data run."""
    for p in sorted(db.SQL_DIR.glob("0*_*.sql")):
        if int(p.name[:3]) <= 40:
            (tmp_path / p.name).write_text(p.read_text())
    db.migrate(empty_pg, tmp_path)
    with db.connect(empty_pg) as conn:
        conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, payload, "
                     "published_seq, published_at) values (gen_random_uuid(), 'grades_short', %s, 'short_v1', 'primary', "
                     "'succeeded', 1, '{}', nextval('job_runs_published_seq'), now())", (D,))
        conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, qc_project_id) "
                     "values (gen_random_uuid(), 'datasets', %s, '-', 'primary', 'succeeded', 1, 1)", (D,))
        conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, error_kind) "
                     "values (gen_random_uuid(), 'data', %s, '-', 'primary', 'failed', 1, 'data_check_failed')", (D,))
    assert db.migrate(empty_pg) == [v for v, _ in db.migrations() if v > 40]
    with db.connect(empty_pg) as conn:
        rows = conn.execute("select product, status, error_kind from job_runs").fetchall()
        assert [tuple(r.values()) for r in rows] == [("data", "failed", "data_check_failed")]
        with pytest.raises(Exception, match="job_runs_status_check"):
            conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt) "
                         "values (gen_random_uuid(), 'data', %s, '-', 'primary', 'duplicate', 2)", (D,))


def test_advisory_lock_is_exclusive(pg):
    with db.connect(pg) as a, db.connect(pg) as b:
        with db.advisory_lock(a, 42) as got_a:
            assert got_a
            with db.advisory_lock(b, 42) as got_b:
                assert not got_b                              # someone else holds it: cannot take it, no waiting
            with db.advisory_lock(b, 43) as other:
                assert other                                  # another key is unaffected
        with db.advisory_lock(b, 42) as got_b:
            assert got_b                                      # a released it: can take it


def test_advisory_lock_can_wait(pg):
    order = []

    def second():
        with db.connect(pg) as conn, db.advisory_lock(conn, 7, wait=True) as got:
            order.append(("second", got))

    with db.connect(pg) as conn:
        with db.advisory_lock(conn, 7):
            t = threading.Thread(target=second)
            t.start()
            t.join(0.3)
            assert t.is_alive() and order == []               # still waiting
        t.join(5)
    assert order == [("second", True)]


# -- run records --

def test_run_lifecycle(db):
    run_id, attempt = runs.start(db, "long_12m", D, "v5", "primary", code_version="abc1234", data_version="d1",
                                 execution="exec-1", started_at=datetime(2026, 11, 19, 23, 40))
    assert attempt == 1
    runs.note(db, run_id, data_through=date(2026, 11, 19), data_version="d2")
    runs.succeed(db, run_id)
    got = runs.last_run(db, "long_12m", D, "v5")
    assert got["status"] == "succeeded" and got["finished_at"] is not None
    assert (got["code_version"], got["data_version"], got["execution"], got["data_through"]) == ("abc1234", "d2", "exec-1",
                                                                                                date(2026, 11, 19))


def test_run_failures_and_attempts(db):
    first, _ = runs.start(db, "long_12m", D, "v5", "primary", code_version="c")
    runs.fail(db, first, "model_error", "x" * 5000)
    second, attempt = runs.start(db, "long_12m", D, "v5", "primary", code_version="c")
    assert attempt == 2
    runs.fail(db, second, "data_not_ready", "not here yet")
    last = runs.last_run(db, "long_12m", D, "v5")
    assert last["run_id"] == second and last["error"] == "not here yet"
    assert sorted(len(r["error"]) for r in runs.search(db, "long_12m", status="failed")) == [12, 4000]    # cut to 4000 characters
    with pytest.raises(ValueError, match="not job_runs fields"):
        runs.note(db, second, counts={"S": 1})


def test_error_kinds_and_products(db):
    for kind in ("fmp_error", "data_check_failed", "model_error", "internal", "data_not_ready"):
        run_id, _ = runs.start(db, "data", D, "-", "primary", code_version="c")
        runs.fail(db, run_id, kind, "reason")
    run_id, _ = runs.start(db, "features", D, "-", "primary", code_version="c")
    runs.succeed(db, run_id)
    assert runs.last_run(db, "features", D, "-")["status"] == "succeeded"
    assert len(runs.search(db, "data")) == 5 and len(runs.search(db, "data", first=D, last=D, limit=3)) == 3



# -- command line --

def test_cli_prints_a_platform_error_with_its_fix_and_no_traceback(monkeypatch, tmp_path, capsys):
    """P4: a QuantLabError reaching the command line is one ✗ line and the → fix, exit 1; anything else stays a traceback (a bug)."""
    monkeypatch.setenv("QUANTLAB_ENV_FILE", str(tmp_path / "nope.env"))
    assert cli.main(["list"]) == 1
    err = capsys.readouterr().err
    assert "✗ the file QUANTLAB_ENV_FILE points to does not exist" in err and "→ create nope.env" in err
    assert "Traceback" not in err


def test_cli_skips_milestones_that_are_not_there(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "backtest" in out and "admin" in out and "fixtures" not in out


@pytest.mark.slow
def test_cli_fake_data_info_and_versions(tmp_path, monkeypatch, capsys):
    root = tmp_path / "d"
    monkeypatch.setenv("QUANTLAB_DATA", str(root))
    assert cli.main(["admin", "data", "fake", str(root), "--companies", "20"]) == 0
    assert cli.main(["admin", "data", "fake", str(root)]) == 1           # already exists: not overwritten
    assert cli.main(["data", "info"]) == 0 and cli.main(["data", "versions", str(root)]) == 0
    out = capsys.readouterr().out
    assert "prices_daily" in out and "Fake data: features" in out and "newest here" in out


def test_pool_is_one_transaction_per_use(pg):
    """The pool is like db.connect: one with block is one transaction, commit on normal exit, roll back on an exception, rows are dicts."""
    pool = db.Pool(pg, max_size=2)
    try:
        with pool() as conn:
            conn.execute("create table pool_t (x int)")
            conn.execute("insert into pool_t values (1)")
        with pytest.raises(RuntimeError):
            with pool() as conn:
                conn.execute("insert into pool_t values (2)")
                raise RuntimeError("rollback")
        with pool() as conn:
            assert conn.execute("select x from pool_t").fetchall() == [{"x": 1}]
    finally:
        pool.close()


def test_pool_is_made_once_under_concurrent_first_requests(pg, monkeypatch):
    """A new instance gets a page's requests all at once: they must share one pool. Without the lock each made its own, and the dropped ones
    logged "RuntimeError: cannot join current thread" on Cloud Run (2026-11-27)."""
    import threading
    import time

    import psycopg_pool
    made = []

    class Slow(psycopg_pool.ConnectionPool):
        def __init__(self, *a, **k):
            made.append(1)
            time.sleep(0.2)                       # widen the window in which the others would also see no pool
            super().__init__(*a, **k)

    monkeypatch.setattr(psycopg_pool, "ConnectionPool", Slow)
    pool = db.Pool(pg, max_size=4)
    start = threading.Barrier(6)

    def first_request():
        start.wait()
        with pool() as conn:
            conn.execute("select 1")

    workers = [threading.Thread(target=first_request) for _ in range(6)]
    try:
        for w in workers:
            w.start()
        for w in workers:
            w.join()
        assert len(made) == 1
    finally:
        pool.close()


def test_env_file(tmp_path, monkeypatch):
    """The .env file is the base and real environment variables win; QUANTLAB_ENV_FILE set to empty reads nothing; a missing file raises; passing a dict never reads a file."""
    f = tmp_path / "my.env"
    f.write_text("# comment\n\nexport QCLAB_DATABASE_URL='postgres://from-file'\nFMP_API_KEY=\"k#1\"\n"
                 "QCLAB_API_TOKEN=file-token\nQUANTLAB_FMP_RATE = 77\nline without equals sign\n", encoding="utf-8")
    assert settings.read_env_file(f) == {"QCLAB_DATABASE_URL": "postgres://from-file", "FMP_API_KEY": "k#1",
                                         "QCLAB_API_TOKEN": "file-token", "QUANTLAB_FMP_RATE": "77"}
    for name in ("QCLAB_DATABASE_URL", "FMP_API_KEY", "QUANTLAB_FMP_RATE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "DEV_FILE", tmp_path / "missing.env.dev")      # this test only looks at the file QUANTLAB_ENV_FILE names
    monkeypatch.setattr(settings, "BASE_FILE", tmp_path / "missing.env")
    monkeypatch.setenv("QUANTLAB_ENV_FILE", str(f))
    monkeypatch.setenv("QCLAB_API_TOKEN", "real-token")
    s = settings.load()
    assert s.database_url == "postgres://from-file" and s.fmp_api_key == "k#1" and s.fmp_rate == 77
    assert s.api_token == "real-token" and s.env_file == f           # both have it: the environment variable wins
    monkeypatch.setenv("QCLAB_API_TOKEN", "")                         # an empty environment variable does not count, fall back to the file
    assert settings.load().api_token == "file-token"
    monkeypatch.setenv("QUANTLAB_ENV_FILE", "")
    s = settings.load()
    assert s.database_url is None and s.env_file is None
    monkeypatch.setenv("QUANTLAB_ENV_FILE", str(tmp_path / "nope.env"))
    with pytest.raises(ConfigError, match="does not exist"):
        settings.load()
    assert settings.load({"QUANTLAB_ENV_FILE": str(f)}).database_url is None      # pass a dict: no file is read


def test_env_layers(tmp_path, monkeypatch):
    """.env.dev, then .env, then the file QUANTLAB_ENV_FILE points to (.env.prod); empty values in files do not override."""
    dev, mine, prod = tmp_path / ".env.dev", tmp_path / ".env", tmp_path / ".env.prod"
    dev.write_text("QCLAB_DATABASE_URL=postgres://dev\nQCLAB_NEON_AUTH_URL=https://auth\n")
    mine.write_text("QCLAB_DATABASE_URL=postgres://member\nQUANTLAB_DATA_ORIGIN=https://svc\nQCLAB_READ_TOKEN=r\n")
    prod.write_text("QCLAB_DATABASE_URL=postgres://prod\nQUANTLAB_DATA_ORIGIN=gs://b\nFMP_API_KEY=k\nQCLAB_READ_TOKEN=\n")
    for name in ("QCLAB_DATABASE_URL", "QUANTLAB_DATA_ORIGIN", "QCLAB_READ_TOKEN", "FMP_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "DEV_FILE", dev)
    monkeypatch.setattr(settings, "BASE_FILE", mine)
    monkeypatch.setattr(settings, "REPO", tmp_path)
    monkeypatch.delenv("QUANTLAB_ENV_FILE")
    s = settings.load()
    assert (s.database_url, s.data_origin, s.read_token, s.fmp_api_key, s.env_file) == ("postgres://member", "https://svc", "r", None, mine)
    assert s.neon_auth_url == "https://auth"                              # from .env.dev, which .env doesn't override
    monkeypatch.setenv("QUANTLAB_ENV_FILE", ".env.prod")                  # Allen: switch to the full-rights values explicitly
    s = settings.load()
    assert (s.database_url, s.data_origin, s.read_token, s.fmp_api_key, s.env_file) == ("postgres://prod", "gs://b", "r", "k", prod)
    monkeypatch.setenv("QUANTLAB_ENV_FILE", "")
    assert settings.load().database_url is None                           # set to empty: no file is read
    monkeypatch.delenv("QUANTLAB_ENV_FILE")
    mine.unlink()
    assert settings.load().env_file == dev                                # only .env.dev (until the repository goes public)
    dev.unlink()
    assert settings.load().env_file is None                               # after: a fresh clone has no file until .env is put in
    monkeypatch.setenv("QCLAB_DATABASE_URL", "postgres://other")
    assert settings.load().database_url == "postgres://other"             # the environment variable in the terminal wins


def test_settings_files_in_git():
    """Until the repository goes public only .env.dev (low-privilege values: the member account, the read-only endpoint) and .env.example
    (names only) are in git; then .env.dev goes too. The image has no .env* (.dockerignore is a whitelist)."""
    import subprocess
    from urllib.parse import urlsplit
    tracked = subprocess.run(["git", "ls-files", ".env*"], cwd=settings.REPO, capture_output=True, text=True, check=True).stdout.split()
    assert set(tracked) <= {".env.dev", ".env.example"} and ".env.example" in tracked
    if ".env.dev" in tracked:
        values = settings.read_env_file(settings.REPO / ".env.dev")
        assert set(values) <= {"QCLAB_DATABASE_URL", "QUANTLAB_DATA_ORIGIN", "QCLAB_READ_TOKEN", "QCLAB_NEON_AUTH_URL"}
        assert values["QUANTLAB_DATA_ORIGIN"].startswith("https://")      # a read-only entry point, not gs://
        assert urlsplit(values["QCLAB_DATABASE_URL"]).username == "qclab_member"   # never qclab_writer
    assert all(v == "" for v in settings.read_env_file(settings.REPO / ".env.example").values())
    ignore = (settings.REPO / ".dockerignore").read_text().splitlines()
    assert ignore[[ln.strip() for ln in ignore].index("*")] == "*"
    assert not any(ln.strip().startswith("!") and ".env" in ln for ln in ignore)


def test_tests_never_read_the_env_file():
    """conftest sets QUANTLAB_ENV_FILE to empty: a no-argument load() in tests cannot read the repo's .env."""
    import os
    assert os.environ["QUANTLAB_ENV_FILE"] == "" and settings.load().env_file is None


def test_code_version_on_cloud_run():
    """With no code version configured (or the image default dev), the cloud uses the Cloud Run revision name; if configured explicitly, use that."""
    assert settings.load({"K_REVISION": "api-quant-lab-00003-abc"}).code_version == "api-quant-lab-00003-abc"
    assert settings.load({"QUANTLAB_CODE_VERSION": "dev", "K_REVISION": "api-quant-lab-00003-abc"}).code_version == "api-quant-lab-00003-abc"
    assert settings.load({"QUANTLAB_CODE_VERSION": "abc1234", "K_REVISION": "r"}).code_version == "abc1234"


def test_advisory_lock_keeps_the_connection_busy(pg):
    """The connection holding the lock sends a query now and then: the database's "kill if idle in a transaction too long" never triggers and the lock stays."""
    with db.connect(pg) as conn:
        conn.execute("set idle_in_transaction_session_timeout = '700ms'")
        with db.advisory_lock(conn, 9, keepalive=0.2) as got:
            assert got
            time.sleep(1.8)                                   # much longer than the timeout
            with db.connect(pg) as other, db.advisory_lock(other, 9) as got_other:
                assert not got_other                          # the lock is still there
        assert conn.execute("select 1 as x").fetchone()["x"] == 1    # the connection is also still alive


def test_advisory_lock_does_not_raise_when_the_connection_died(pg, capsys):
    """No keepalive and the connection killed by the database (what happened online on 2026-11-21): no exception on exit, one log line; the lock was released with the connection."""
    with db.connect(pg) as conn:
        conn.execute("set idle_in_transaction_session_timeout = '300ms'")
        with db.advisory_lock(conn, 10, keepalive=None) as got:
            assert got
            time.sleep(1.2)
    assert "db.advisory_lock.lost" in capsys.readouterr().out
    with db.connect(pg) as other, db.advisory_lock(other, 10) as got:
        assert got
