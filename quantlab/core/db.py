"""Postgres 的连接、迁移和锁。从 legends/qc-lab/qclab/core/db.py 搬来，加了 advisory_lock。

连接都是短的：任务每一小步开一个，不在一次长时间的计算期间一直占着（Neon 会关掉空闲的连接，
也没有什么需要那么长的事务）。查询结果的行是字典。
"""
import threading
import time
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


class Pool:
    """给 HTTP 服务用的连接池。调用 pool() 得到和 connect(url) 一样的上下文管理器（一个事务，行是字典）。

    为什么要：连 Neon 建一次连接要 0.2–0.3 秒（TLS + 认证），控制台每个请求都新建一次，光这一步就占了一半时间。
    - 空闲超过 max_idle 秒的连接会关掉、最少可以一个不留（min_size=0），Neon 的计算节点照样能休眠；
      max_idle 比 Neon 的 5 分钟休眠短，免得拿到一个已经被它关掉的连接。
    - 空闲超过 fresh 秒的连接，借出去之前先检查一下还活着（多一次来回，约 0.04 秒，比新建便宜得多），
      断了就换一个新的；刚还回来的连接不检查（点页面时请求一个接一个，省下这一次来回）。
    - 第一次用的时候才打开，所以只是建 app（测试）不会去连数据库。
    """

    def __init__(self, url, max_size=8, max_idle=240.0, fresh=30.0):
        self.url, self.max_size, self.max_idle, self.fresh = url, max_size, max_idle, fresh
        self._pool = None
        self._returned = {}          # id(连接) → 上次还回池子的时间

    def _check(self, conn):
        if time.monotonic() - self._returned.get(id(conn), float("-inf")) > self.fresh:
            from psycopg_pool import ConnectionPool
            ConnectionPool.check_connection(conn)

    def _reset(self, conn):
        self._returned[id(conn)] = time.monotonic()

    def _open(self):
        if self._pool is None:
            from psycopg_pool import ConnectionPool
            self._pool = ConnectionPool(self.url, min_size=0, max_size=self.max_size, max_idle=self.max_idle,
                                        kwargs={"row_factory": dict_row}, check=self._check, reset=self._reset,
                                        open=True, name="quantlab")
        return self._pool

    def __call__(self):
        return self._open().connection()

    def close(self):
        if self._pool is not None:
            self._pool.close()
            self._pool = None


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

    按"哪些编号还没执行过"来判断，不是按"最大的编号"。所以各个领域各用各的号段（.claude/rules/sql.md）、小号后合并进来也会执行：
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


KEEPALIVE_SECONDS = 60.0       # 拿着锁的连接每隔这么久发一次 select 1


@contextmanager
def advisory_lock(conn, key: int, wait: bool = False, keepalive: float | None = KEEPALIVE_SECONDS):
    """会话级的锁，给"同一时刻只能有一个在跑"的事情用（每日流水线、写数据仓库）。

        with connect(url) as conn, advisory_lock(conn, KEY) as got:
            if not got: return        # 别人正拿着

    wait=False：抢不到就给 False，不等。wait=True：一直等到拿到，给 True。
    离开代码块时放锁（连接断了也会自动放）。

    **拿着锁的这段时间，连接每隔 keepalive 秒发一次 `select 1`**（后台线程；keepalive=None 不发）。
    流水线一跑就是几十分钟，这条连接一直开着一个事务却什么都不做，Neon 会在 5 分钟后把它掐掉
    （idle-in-transaction timeout）：锁跟着没了，离开时放锁还会报错。2026-11-21 第一次在云上真跑就是这样：
    评级都发布了，接口却返回 500。隔一会儿发一条查询，它就不算"闲着"，数据库的计算节点也不会休眠。

    放锁时连接已经断了：不抛异常（锁已经随连接放掉了），返回前打一行日志。里面的活已经干完，不该因为这个算失败。"""
    if wait:
        conn.execute("select pg_advisory_lock(%s)", (key,))
        got = True
    else:
        got = conn.execute("select pg_try_advisory_lock(%s) as got", (key,)).fetchone()["got"]
    stop = threading.Event()
    beat = None
    if got and keepalive:
        def run():
            while not stop.wait(keepalive):
                try:
                    conn.execute("select 1")
                except psycopg.Error:
                    return                                   # 连接断了：不再发，放锁的时候会记一笔
        beat = threading.Thread(target=run, name="advisory-lock-keepalive", daemon=True)
        beat.start()
    try:
        yield got
    finally:
        stop.set()
        if beat is not None:
            beat.join(timeout=30)
        if got:
            try:
                conn.execute("select pg_advisory_unlock(%s)", (key,))
            except psycopg.Error as e:
                from .log import log
                log("db.advisory_lock.lost", severity="WARNING", key=key, error=f"{type(e).__name__}: {e}"[:300])
                conn.close()                                 # 断了的连接标成已关，外层的 with 就不会再去提交它
