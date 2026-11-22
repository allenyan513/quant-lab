"""所有里程碑的测试共用的夹具（契约 K17）。这个文件归 M0，别的里程碑不改它。

    store        假数据目录，整个测试会话只生成一次，只读（不要往里写）
    fresh_store  每个测试一份可写的副本
    portal       DataPortal(store)，全部可见
    settings     指向临时目录的 Settings
    pg           一个迁移到最新的空数据库的地址
    connect      () -> 数据库连接的上下文管理器（core.db.connect 绑好地址）
    db           一个打开的数据库连接，测试结束时提交

Postgres 从哪来：环境变量 QUANTLAB_TEST_DATABASE_URL（一个可以建库的服务器；CI 用服务容器）；
没有的话用本机的 initdb 临时起一个（只听 Unix 套接字）。两样都没有，用到数据库的测试跳过。
"""
import os
import shutil
import subprocess
import tempfile
import uuid
from functools import partial

import psycopg
import pytest

from quantlab.core import db as db_mod
from quantlab.core.settings import Settings
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.testing.fixtures import make_store

# 测试一律不读 .env：本机的 .env 可能指着线上的数据库。要在任何 settings.load() 之前设好，所以放在模块最上面
os.environ["QUANTLAB_ENV_FILE"] = ""
# 终端里 export 过的也清掉（source 过 .env、用了 direnv）：不带参数的 settings.load() 会读它们，连到线上的库和桶
for _name in ("QCLAB_DATABASE_URL", "QCLAB_API_TOKEN", "QUANTLAB_DATA", "QUANTLAB_DATA_ORIGIN", "QUANTLAB_DATA_BUCKET",
              "FMP_API_KEY", "QUANTLAB_ADMIN_EMAIL", "QUANTLAB_ADMIN_PASSWORD"):
    os.environ.pop(_name, None)


@pytest.fixture(scope="session")
def store(tmp_path_factory) -> Store:
    return make_store(tmp_path_factory.mktemp("store"))


@pytest.fixture
def fresh_store(store, tmp_path) -> Store:
    root = tmp_path / "data"
    shutil.copytree(store.root, root)
    return Store(root)


@pytest.fixture
def portal(store) -> DataPortal:
    return DataPortal(store)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_root=tmp_path / "data", code_version="test")


@pytest.fixture(scope="session")
def pg_server():
    url = os.environ.get("QUANTLAB_TEST_DATABASE_URL")
    if url:
        yield url
        return
    if not shutil.which("initdb") or not shutil.which("pg_ctl"):
        pytest.skip("没有 Postgres：设置 QUANTLAB_TEST_DATABASE_URL，或者装上 initdb")
    tmp = tempfile.mkdtemp(prefix="ql-pg-")              # 路径要短：Unix 套接字的路径有长度上限
    data, sock = os.path.join(tmp, "data"), os.path.join(tmp, "s")
    os.mkdir(sock)
    env = {**os.environ, "LC_ALL": "C"}                  # macOS：没有 locale 时 postmaster 不肯启动
    subprocess.run(["initdb", "-D", data, "-U", "postgres", "--auth=trust", "-E", "UTF8"], check=True,
                   stdout=subprocess.DEVNULL, env=env)
    subprocess.run(["pg_ctl", "-D", data, "-o", f"-k {sock} -c listen_addresses=''", "-w", "-l",
                    os.path.join(tmp, "log"), "start"], check=True, stdout=subprocess.DEVNULL, env=env)
    try:
        yield f"postgresql://postgres@/postgres?host={sock}"
    finally:
        subprocess.run(["pg_ctl", "-D", data, "-m", "immediate", "stop"], stdout=subprocess.DEVNULL, check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def _with_db(url, name):
    if "?" in url:
        base, query = url.split("?", 1)
        return f"{base.rsplit('/', 1)[0]}/{name}?{query}"
    return f"{url.rsplit('/', 1)[0]}/{name}"


@pytest.fixture
def empty_pg(pg_server):
    """一个全新的、还没有做任何迁移的数据库的地址。测迁移本身用。"""
    name = "t_" + uuid.uuid4().hex[:12]
    with psycopg.connect(pg_server, autocommit=True) as c:
        c.execute(f"create database {name}")
    yield _with_db(pg_server, name)
    with psycopg.connect(pg_server, autocommit=True) as c:
        c.execute(f"drop database {name} with (force)")


@pytest.fixture
def pg(empty_pg):
    db_mod.migrate(empty_pg)
    return empty_pg


@pytest.fixture
def connect(pg):
    return partial(db_mod.connect, pg)


@pytest.fixture
def db(connect):
    with connect() as conn:
        yield conn
