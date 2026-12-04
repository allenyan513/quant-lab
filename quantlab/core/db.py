"""Postgres connections, migrations and locks. Moved from legends/qc-lab/qclab/core/db.py, with advisory_lock added.

Connections are short: a job opens one per small step and does not hold one through a long computation (Neon closes idle connections,
and nothing needs a transaction that long). Query result rows are dicts.
"""
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg.rows import dict_row

SQL_DIR = Path(__file__).resolve().parents[2] / "sql"     # locally <repo>/sql, in the image /app/sql


@contextmanager
def connect(url):
    """One transaction: commit when the block ends normally, roll back on an exception."""
    with psycopg.connect(url, row_factory=dict_row) as conn:
        yield conn


class Pool:
    """Connection pool for the HTTP service. Calling pool() gives the same context manager as connect(url) (one transaction, rows are dicts).

    Why: opening a connection to Neon takes 0.2-0.3 s (TLS + auth), and the console opened a new one per request, so this step alone took half the time.
    - Connections idle for more than max_idle seconds are closed, down to none at all (min_size=0), so the Neon compute can still sleep;
      max_idle is shorter than Neon's 5-minute sleep, so we don't get a connection it has already closed.
    - A connection idle for more than fresh seconds is checked for being alive before it is lent out (one extra round trip, about 0.04 s, much cheaper than a new one),
      and replaced by a new one if broken; a connection that was just returned is not checked (page clicks send requests back to back, this saves the round trip).
    - Opened on first use, so just building the app (in tests) does not connect to the database. Under a lock: a new instance gets a page's
      requests all at once, and without it each made its own pool; the extra ones were dropped and logged "cannot join current thread" (2026-11-27).
    """

    def __init__(self, url, max_size=8, max_idle=240.0, fresh=30.0):
        self.url, self.max_size, self.max_idle, self.fresh = url, max_size, max_idle, fresh
        self._pool = None
        self._lock = threading.Lock()
        self._returned = {}          # id(connection) -> time it was last returned to the pool

    def _check(self, conn):
        if time.monotonic() - self._returned.get(id(conn), float("-inf")) > self.fresh:
            from psycopg_pool import ConnectionPool
            ConnectionPool.check_connection(conn)

    def _reset(self, conn):
        self._returned[id(conn)] = time.monotonic()

    def _open(self):
        if self._pool is not None:
            return self._pool
        with self._lock:
            if self._pool is None:
                from psycopg_pool import ConnectionPool
                self._pool = ConnectionPool(self.url, min_size=0, max_size=self.max_size, max_idle=self.max_idle,
                                            kwargs={"row_factory": dict_row}, check=self._check, reset=self._reset,
                                            open=True, name="quantlab")
        return self._pool

    def __call__(self):
        return self._open().connection()

    def close(self):
        with self._lock:
            if self._pool is not None:
                self._pool.close()
                self._pool = None


def migrations(sql_dir=SQL_DIR):
    """[(number, path)], from files named NNN_name.sql, ordered by number. There may be gaps between numbers."""
    out = []
    for p in sorted(Path(sql_dir).glob("*.sql")):
        head = p.name.split("_", 1)[0]
        if not head.isdigit():
            raise ValueError(f"{p.name}: migration files must be named NNN_name.sql")
        out.append((int(head), p))
    versions = [v for v, _ in out]
    if len(set(versions)) != len(versions):
        raise ValueError(f"two migration files share a number: {versions}")
    return sorted(out)


def pending(conn, sql_dir=SQL_DIR) -> list[int]:
    """Numbers in sql/ with no record in schema_migrations yet (all of them when the table doesn't exist). Read only."""
    if conn.execute("select to_regclass('schema_migrations') is not null as ok").fetchone()["ok"]:
        done = {r["version"] for r in conn.execute("select version from schema_migrations")}
    else:
        done = set()
    return [v for v, _ in migrations(sql_dir) if v not in done]


MIGRATE_LOCK = 7_310_001       # key of pg_advisory_xact_lock: only one migration at a time


def migrate(url, sql_dir=SQL_DIR):
    """Run the migrations that have no record in schema_migrations. All in one transaction, under one lock: if two run at once, the later one
    waits for the earlier one to finish, then finds nothing to do. The online database is migrated by hand (ql admin db migrate), never at startup.

    Decided by "which numbers have not run yet", not by "the largest number": if two branches merge one after the other and the smaller number arrives later, it still runs.
    Returns the numbers run this time."""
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


KEEPALIVE_SECONDS = 60.0       # the connection holding the lock sends a select 1 this often


@contextmanager
def advisory_lock(conn, key: int, wait: bool = False, keepalive: float | None = KEEPALIVE_SECONDS):
    """Session-level lock, for things that "must run only one at a time" (the daily pipeline, writing the data warehouse).

        with connect(url) as conn, advisory_lock(conn, KEY) as got:
            if not got: return        # someone else holds it

    wait=False: if it cannot be taken return False, do not wait. wait=True: wait until it is taken, return True.
    The lock is released when leaving the block (also automatically if the connection drops).

    **While the lock is held, the connection sends `select 1` every keepalive seconds** (background thread; keepalive=None sends nothing).
    A pipeline run takes tens of minutes, and this connection stays in an open transaction doing nothing; Neon kills it after 5 minutes
    (idle-in-transaction timeout): the lock goes with it, and releasing it on exit raises an error. The first real run in the cloud on 2026-11-21 hit exactly this:
    the grades were all published, but the API returned 500. Sending a query now and then means it is not "idle", and the database compute does not sleep either.

    If the connection is already gone when releasing: no exception (the lock was released with the connection), one log line before returning. The work inside is already done, so this must not count as a failure."""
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
                    return                                   # connection dropped: stop sending, the release will note it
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
                conn.close()                                 # mark the broken connection as closed so the outer with does not try to commit it


# -- what a connection string points at (ql admin web, the local console) --

LOCAL_HOSTS = ("", "localhost", "127.0.0.1", "::1")


def is_local(url: str) -> bool:
    """Whether the database address points to this machine (including Unix sockets: host is a path). Only the host name is looked at, the address is not printed."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if "host=/" in (parts.query or ""):
        return True
    return host in LOCAL_HOSTS


def member(url: str) -> bool:
    """Whether it is connected as the member account (qclab_member: can read, can only write research and backtest results)."""
    return urlsplit(url).username == "qclab_member"
