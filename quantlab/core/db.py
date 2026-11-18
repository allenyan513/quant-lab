"""Postgres 的连接、迁移和锁（契约 K9）。从 legends/qc-lab/qclab/core/db.py 搬来，加了 advisory_lock。

连接都是短的：任务每一小步开一个，不在一次长时间的计算期间一直占着（Neon 会关掉空闲的连接，
也没有什么需要那么长的事务）。查询结果的行是字典。
"""
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

SQL_DIR = Path(__file__).resolve().parents[2] / "sql"     # 本地是 <仓库>/sql，镜像里是 /app/sql


@contextmanager
def connect(url):
    """一个事务：代码块正常结束就提交，抛异常就回滚。"""
    with psycopg.connect(url, row_factory=dict_row) as conn:
        yield conn


def migrations(sql_dir=SQL_DIR):
    """[(编号, 路径)]，来自名字是 NNN_name.sql 的文件，按编号从小到大。编号之间可以有空号。"""
    out = []
    for p in sorted(Path(sql_dir).glob("*.sql")):
        head = p.name.split("_", 1)[0]
        if not head.isdigit():
            raise ValueError(f"{p.name}：迁移文件的名字必须是 NNN_name.sql")
        out.append((int(head), p))
    versions = [v for v, _ in out]
    if len(set(versions)) != len(versions):
        raise ValueError(f"有两个迁移文件用了同一个编号：{versions}")
    return sorted(out)


MIGRATE_LOCK = 7_310_001       # pg_advisory_xact_lock 的键：同一时刻只有一个在做迁移


def migrate(url, sql_dir=SQL_DIR):
    """执行 schema_migrations 里还没有记录的迁移。全部在一个事务里、在一把锁下面做，所以服务和任务都可以在
    启动时调它：后到的等前一个做完，然后发现没有要做的了。

    按"哪些编号还没执行过"来判断，不是按"最大的编号"。所以几个里程碑各用各的号段、先后合并进来都没有问题：
    后合并进来的小编号照样会被执行。返回这次执行了的编号。"""
    with connect(url) as conn:
        conn.execute("select pg_advisory_xact_lock(%s)", (MIGRATE_LOCK,))
        conn.execute("create table if not exists schema_migrations "
                     "(version int primary key, applied_at timestamptz not null default now())")
        done = {r["version"] for r in conn.execute("select version from schema_migrations")}
        applied = []
        for version, path in migrations(sql_dir):
            if version in done:
                continue
            conn.execute(path.read_text())
            conn.execute("insert into schema_migrations (version) values (%s)", (version,))
            applied.append(version)
    return applied


@contextmanager
def advisory_lock(conn, key: int, wait: bool = False):
    """会话级的锁，给"同一时刻只能有一个在跑"的事情用（每日流水线、写数据仓库）。

        with connect(url) as conn, advisory_lock(conn, KEY) as got:
            if not got: return        # 别人正拿着

    wait=False：抢不到就给 False，不等。wait=True：一直等到拿到，给 True。
    离开代码块时放锁（连接断了也会自动放）。"""
    if wait:
        conn.execute("select pg_advisory_lock(%s)", (key,))
        got = True
    else:
        got = conn.execute("select pg_try_advisory_lock(%s) as got", (key,)).fetchone()["got"]
    try:
        yield got
    finally:
        if got:
            conn.execute("select pg_advisory_unlock(%s)", (key,))
