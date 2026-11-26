"""配置、表结构、数据库迁移和锁、运行记录、命令行分发器。"""
import threading
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from quantlab import cli
from quantlab.contracts.errors import DataCheckFailed, NotSupported, SchemaError
from quantlab.contracts.schemas import FEATURE_BASE, STATEMENT_ITEMS, TABLES
from quantlab.core import db, runs, settings
from quantlab.data.store import Store

D = date(2026, 11, 20)


# —— 配置 ——

def test_settings_defaults_and_overrides():
    s = settings.load({})
    assert s.data_root == settings.REPO / "data" and s.database_url is None and s.api_token is None
    assert (s.fmp_rate, s.fmp_budget_gb, s.gcp_region) == (120, 10.0, "us-east1")
    assert s.gcp_project is None and s.data_origin is None and s.code_version
    s = settings.load({"QUANTLAB_DATA": "/data", "QCLAB_DATABASE_URL": "postgres://x",
                       "QCLAB_API_TOKEN": "t", "FMP_API_KEY": "k", "QUANTLAB_FMP_RATE": "300",
                       "QUANTLAB_FMP_BUDGET_GB": "2.5", "QUANTLAB_CODE_VERSION": "abc1234", "CLOUD_RUN_EXECUTION": "e1",
                       "QUANTLAB_GCP_PROJECT": "p", "QUANTLAB_GCP_REGION": "us-west1"})
    assert s == settings.Settings(Path("/data"), "postgres://x", "t", "k", 300, 2.5, "abc1234", "e1", "p",
                                  "us-west1")
    assert s.db_url() == "postgres://x"
    with pytest.raises(RuntimeError, match="QCLAB_DATABASE_URL"):
        settings.load({}).db_url()


# —— 表结构 ——

def test_every_table_has_a_sane_spec():
    for name, spec in TABLES.items():
        assert spec.name == name and set(spec.key) <= set(spec.columns)
        assert name == "calendar" or "known_date" in spec.columns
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
    (lambda d: d.assign(date=["不是日期", "2024-01-03"]), "date"),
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


# —— 迁移和锁 ——

def test_migrate_from_scratch_then_nothing_left(empty_pg):
    # 以后还会加迁移，所以不写死全部编号：
    # 空库上执行的是 sql/ 里全部的迁移，001–005 排在最前面
    applied = db.migrate(empty_pg)
    assert applied == [v for v, _ in db.migrations()] and applied[:5] == [1, 2, 3, 4, 5]
    assert db.migrate(empty_pg) == []
    with db.connect(empty_pg) as conn:
        cols = {r["column_name"]: r["is_nullable"] for r in conn.execute(
            "select column_name, is_nullable from information_schema.columns where table_name = 'job_runs'")}
    assert cols["qc_project_id"] == "YES" and "code_version" in cols and "data_version" in cols


def test_migrate_applies_a_lower_number_that_arrives_later(empty_pg, tmp_path):
    """两个分支先后合并：先合并了大号，后合并进来的小号照样要执行。"""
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
    with pytest.raises(ValueError, match="NNN_name.sql"):
        db.migrations(tmp_path)


def test_005_keeps_old_rows(empty_pg, tmp_path):
    """在只跑到 004、里面有 QC 时期记录的库上跑 005：旧记录原样，新加的两列为空。"""
    for p in sorted(db.SQL_DIR.glob("00[1-4]_*.sql")):
        (tmp_path / p.name).write_text(p.read_text())
    assert db.migrate(empty_pg, tmp_path) == [1, 2, 3, 4]
    with db.connect(empty_pg) as conn:
        conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, qc_project_id, "
                     "error_kind) values (gen_random_uuid(), 'grades', %s, 'v2', 'primary', 'failed', 1, 38646003, 'node_busy')", (D,))
    assert db.migrate(empty_pg) == [v for v, _ in db.migrations() if v >= 5]     # 005 和之后的迁移
    with db.connect(empty_pg) as conn:
        row = conn.execute("select * from job_runs").fetchone()
    assert (row["qc_project_id"], row["error_kind"], row["code_version"], row["data_version"]) == (38646003, "node_busy", None, None)


def test_advisory_lock_is_exclusive(pg):
    with db.connect(pg) as a, db.connect(pg) as b:
        with db.advisory_lock(a, 42) as got_a:
            assert got_a
            with db.advisory_lock(b, 42) as got_b:
                assert not got_b                              # 别人拿着：抢不到，不等
            with db.advisory_lock(b, 43) as other:
                assert other                                  # 别的键不受影响
        with db.advisory_lock(b, 42) as got_b:
            assert got_b                                      # a 放了：能拿到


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
            assert t.is_alive() and order == []               # 还在等
        t.join(5)
    assert order == [("second", True)]


# —— 运行记录 ——

def test_run_lifecycle_publish_and_feed(db):
    run_id, attempt = runs.start(db, "grades", D, "v4", "primary", code_version="abc1234", data_version="d1",
                                 execution="exec-1", started_at=datetime(2026, 11, 19, 23, 40))
    assert attempt == 1
    runs.note(db, run_id, counts={"S": 1}, universe_size=10, schema_version=2, payload_hash="h", data_through=date(2026, 11, 19))
    seq = runs.publish(db, run_id, '{"as_of":"2026-11-20"}')
    got = runs.published(db, "grades", D, "v4", with_payload=True)
    assert got["published_seq"] == seq and got["status"] == "succeeded" and got["payload_text"] == '{"as_of":"2026-11-20"}'
    assert (got["code_version"], got["data_version"], got["execution"], got["counts"]) == ("abc1234", "d1", "exec-1", {"S": 1})
    assert got["qc_project_id"] is None
    assert runs.latest_published(db, "grades", "primary")["run_id"] == run_id
    assert runs.latest_published(db, "grades", "shadow") is None
    assert [r["seq"] for r in runs.feed(db, "grades", 0, ["primary", "shadow"], 50)] == [seq]
    assert runs.feed(db, "grades", seq, ["primary"], 50) == [] and runs.feed(db, "grades_short", 0, ["primary"], 50) == []


def test_run_failures_and_attempts(db):
    first, _ = runs.start(db, "grades", D, "v4", "primary", code_version="c")
    runs.finish(db, first, "failed", "model_error", "x" * 5000)
    second, attempt = runs.start(db, "grades", D, "v4", "primary", code_version="c")
    assert attempt == 2
    runs.finish(db, second, "failed", "data_not_ready", "not here yet")
    last = runs.last_run(db, "grades", D, "v4")
    assert last["run_id"] == second and last["error"] == "not here yet"
    assert sorted(len(r["error"]) for r in runs.search(db, "grades", status="failed")) == [12, 4000]    # 截到 4000 字
    assert runs.failed_attempts(db, "grades", D, "v4") == 2
    assert runs.failed_attempts(db, "grades", D, "v4", not_counted=["data_not_ready"]) == 1
    assert runs.published(db, "grades", D, "v4") is None
    with pytest.raises(ValueError):
        runs.finish(db, second, "succeeded")
    with pytest.raises(ValueError, match="not job_runs fields"):
        runs.note(db, second, backtest_id="x")


def test_new_error_kinds_and_products(db):
    for kind in ("fmp_error", "data_check_failed", "model_error", "validate_failed", "timeout", "internal", "data_not_ready"):
        run_id, _ = runs.start(db, "data", D, "-", "primary", code_version="c")
        runs.finish(db, run_id, "failed", kind, "reason")
    run_id, _ = runs.start(db, "features", D, "-", "primary", code_version="c")
    runs.succeed(db, run_id)
    assert runs.last_run(db, "features", D, "-")["status"] == "succeeded"
    assert len(runs.search(db, "data")) == 7 and len(runs.search(db, "data", first=D, last=D, limit=3)) == 3
    board = runs.board(db, "features", D)
    assert len(board) == 1 and not board[0]["published"]


def test_duplicate_publication_is_refused_by_the_database(db):
    import psycopg
    a, _ = runs.start(db, "grades", D, "v4", "primary", code_version="c")
    runs.publish(db, a, "{}")
    b, _ = runs.start(db, "grades", D, "v4", "primary", code_version="c")
    with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
        runs.publish(db, b, "{}")
    runs.finish(db, b, "duplicate")
    assert runs.board(db, "grades", D)[0]["published"]              # 格子图取已发布的那次，不取后来的那次


# —— 命令行 ——

def test_cli_skips_milestones_that_are_not_there(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "store" in out and "fixtures" in out


def test_cli_store_and_fixtures(tmp_path, monkeypatch, capsys):
    root = tmp_path / "d"
    monkeypatch.setenv("QUANTLAB_DATA", str(root))
    assert cli.main(["fixtures", "make", str(root), "--companies", "20"]) == 0
    assert cli.main(["fixtures", "make", str(root)]) == 1           # 已经有了：不覆盖
    assert cli.main(["store", "info"]) == 0 and cli.main(["store", "versions"]) == 0
    out = capsys.readouterr().out
    assert "prices_daily" in out and "Fake data: features" in out
    first = Store.versions(root)[-1]["version"]
    assert cli.main(["store", "rollback", first]) == 0 and Store(root).version == first


def test_pool_is_one_transaction_per_use(pg):
    """连接池和 db.connect 一样：一次 with 是一个事务，正常结束提交、抛异常回滚，行是字典。"""
    pool = db.Pool(pg, max_size=2)
    try:
        with pool() as conn:
            conn.execute("create table pool_t (x int)")
            conn.execute("insert into pool_t values (1)")
        with pytest.raises(RuntimeError):
            with pool() as conn:
                conn.execute("insert into pool_t values (2)")
                raise RuntimeError("回滚")
        with pool() as conn:
            assert conn.execute("select x from pool_t").fetchall() == [{"x": 1}]
    finally:
        pool.close()


def test_env_file(tmp_path, monkeypatch):
    """.env 文件垫底，真正的环境变量优先；QUANTLAB_ENV_FILE 设成空就不读；指的文件不在就报错；传字典时从不读文件。"""
    f = tmp_path / "my.env"
    f.write_text("# 注释\n\nexport QCLAB_DATABASE_URL='postgres://from-file'\nFMP_API_KEY=\"k#1\"\n"
                 "QCLAB_API_TOKEN=file-token\nQUANTLAB_FMP_RATE = 77\n没有等号的行\n", encoding="utf-8")
    assert settings.read_env_file(f) == {"QCLAB_DATABASE_URL": "postgres://from-file", "FMP_API_KEY": "k#1",
                                         "QCLAB_API_TOKEN": "file-token", "QUANTLAB_FMP_RATE": "77"}
    for name in ("QCLAB_DATABASE_URL", "FMP_API_KEY", "QUANTLAB_FMP_RATE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "DEV_FILE", tmp_path / "没有.env.dev")      # 这个测试只看第二层
    monkeypatch.setenv("QUANTLAB_ENV_FILE", str(f))
    monkeypatch.setenv("QCLAB_API_TOKEN", "real-token")
    s = settings.load()
    assert s.database_url == "postgres://from-file" and s.fmp_api_key == "k#1" and s.fmp_rate == 77
    assert s.api_token == "real-token" and s.env_file == f           # 两边都有：环境变量赢
    monkeypatch.setenv("QCLAB_API_TOKEN", "")                         # 空的环境变量不算，退回文件里的
    assert settings.load().api_token == "file-token"
    monkeypatch.setenv("QUANTLAB_ENV_FILE", "")
    s = settings.load()
    assert s.database_url is None and s.env_file is None
    monkeypatch.setenv("QUANTLAB_ENV_FILE", str(tmp_path / "nope.env"))
    with pytest.raises(RuntimeError, match="does not exist"):
        settings.load()
    assert settings.load({"QUANTLAB_ENV_FILE": str(f)}).database_url is None      # 传字典：不读文件


def test_env_dev_is_the_base_layer(tmp_path, monkeypatch):
    """.env.dev 打底，.env（或 QUANTLAB_ENV_FILE 指的文件）盖过它，文件里的空值不盖。"""
    dev, mine = tmp_path / ".env.dev", tmp_path / ".env"
    dev.write_text("QCLAB_DATABASE_URL=postgres://dev\nQUANTLAB_DATA_ORIGIN=https://svc\nQCLAB_READ_TOKEN=r\n")
    mine.write_text("FMP_API_KEY=k\nQCLAB_READ_TOKEN=\n")
    for name in ("QCLAB_DATABASE_URL", "QUANTLAB_DATA_ORIGIN", "QCLAB_READ_TOKEN", "FMP_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "DEV_FILE", dev)
    monkeypatch.setattr(settings, "REPO", tmp_path)
    monkeypatch.delenv("QUANTLAB_ENV_FILE")
    s = settings.load()
    assert (s.database_url, s.data_origin, s.read_token, s.fmp_api_key) == ("postgres://dev", "https://svc", "r", "k")
    assert s.env_file == mine
    mine.unlink()
    assert settings.load().env_file == dev                                # 只有 .env.dev
    prod = tmp_path / ".env.prod"
    prod.write_text("QCLAB_DATABASE_URL=postgres://prod\nQUANTLAB_DATA_ORIGIN=gs://b\n")
    monkeypatch.setenv("QUANTLAB_ENV_FILE", ".env.prod")                  # 应急：明确地切到线上
    s = settings.load()
    assert (s.database_url, s.data_origin, s.read_token) == ("postgres://prod", "gs://b", "r")
    monkeypatch.setenv("QUANTLAB_ENV_FILE", "")
    assert settings.load().database_url is None                           # 设成空：两层都不读
    monkeypatch.delenv("QUANTLAB_ENV_FILE")
    monkeypatch.setenv("QCLAB_DATABASE_URL", "postgres://other")
    assert settings.load().database_url == "postgres://other"             # 终端里的环境变量最优先


def test_repo_env_dev_holds_only_low_privilege_values():
    """进 git 的 .env.dev 只能有数据库的队员账号和只读的数据入口；镜像里没有任何 .env*（.dockerignore 是白名单）。"""
    values = settings.read_env_file(settings.REPO / ".env.dev")
    assert set(values) <= {"QCLAB_DATABASE_URL", "QUANTLAB_DATA_ORIGIN", "QCLAB_READ_TOKEN"}
    assert values["QUANTLAB_DATA_ORIGIN"].startswith("https://")          # 只读的入口，不是 gs://
    from urllib.parse import urlsplit
    assert urlsplit(values["QCLAB_DATABASE_URL"]).username == "qclab_member"   # 队员账号，绝不能是 qclab_writer
    ignore = (settings.REPO / ".dockerignore").read_text().splitlines()
    assert ignore[[ln.strip() for ln in ignore].index("*")] == "*"
    assert not any(ln.strip().startswith("!") and ".env" in ln for ln in ignore)


def test_tests_never_read_the_env_file():
    """conftest 把 QUANTLAB_ENV_FILE 设成了空：测试里不带参数的 load() 读不到仓库的 .env。"""
    import os
    assert os.environ["QUANTLAB_ENV_FILE"] == "" and settings.load().env_file is None


def test_code_version_on_cloud_run():
    """没配代码版本（或者是镜像的默认值 dev）时，云上用 Cloud Run 的修订版本名；明确配了就用配的。"""
    assert settings.load({"K_REVISION": "api-quant-lab-00003-abc"}).code_version == "api-quant-lab-00003-abc"
    assert settings.load({"QUANTLAB_CODE_VERSION": "dev", "K_REVISION": "api-quant-lab-00003-abc"}).code_version == "api-quant-lab-00003-abc"
    assert settings.load({"QUANTLAB_CODE_VERSION": "abc1234", "K_REVISION": "r"}).code_version == "abc1234"


def test_advisory_lock_keeps_the_connection_busy(pg):
    """拿着锁的连接隔一会儿发一次查询：数据库的"事务里闲着太久就掐掉"不会触发，锁一直在。"""
    with db.connect(pg) as conn:
        conn.execute("set idle_in_transaction_session_timeout = '700ms'")
        with db.advisory_lock(conn, 9, keepalive=0.2) as got:
            assert got
            time.sleep(1.8)                                   # 比超时长得多
            with db.connect(pg) as other, db.advisory_lock(other, 9) as got_other:
                assert not got_other                          # 锁还在
        assert conn.execute("select 1 as x").fetchone()["x"] == 1    # 连接也还活着


def test_advisory_lock_does_not_raise_when_the_connection_died(pg, capsys):
    """不保活、连接被数据库掐了（2026-11-21 线上的情况）：离开时不抛异常，打一行日志；锁已经随连接放掉。"""
    with db.connect(pg) as conn:
        conn.execute("set idle_in_transaction_session_timeout = '300ms'")
        with db.advisory_lock(conn, 10, keepalive=None) as got:
            assert got
            time.sleep(1.2)
    assert "db.advisory_lock.lost" in capsys.readouterr().out
    with db.connect(pg) as other, db.advisory_lock(other, 10) as got:
        assert got
