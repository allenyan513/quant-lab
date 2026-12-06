"""Fixtures shared by all tests.

    store        fake data directory, generated once per test session, read-only (do not write to it)
    fresh_store  a writable copy for each test
    portal       DataPortal(store), everything visible
    settings     Settings pointing to a temporary directory
    pg           the address of an empty database migrated to the latest
    connect      () -> context manager for a database connection (core.db.connect with the address bound)
    db           an open database connection, committed when the test ends

Where Postgres comes from: the environment variable QUANTLAB_TEST_DATABASE_URL (a server that can create databases; CI uses a service container);
if absent, a temporary one is started with the local initdb (listening only on a Unix socket). With neither, tests that use the database are skipped.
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

# Tests never read .env: the local .env may point at the online database. This must be set before any settings.load(), so it is at the top of the module
os.environ["QUANTLAB_ENV_FILE"] = ""
# also clear what was exported in the terminal (sourced .env, used direnv): a no-argument settings.load() would read them and connect to the online database and bucket
for _name in ("QUANTLAB_DATABASE_URL", "QUANTLAB_API_TOKEN", "QUANTLAB_DATA", "QUANTLAB_DATA_ORIGIN",
              "QUANTLAB_FMP_API_KEY"):
    os.environ.pop(_name, None)


# Keeps the fast tests fast. CI sets QUANTLAB_SLOW_LIMIT (seconds): a test that is marked neither `slow` nor `guard` and
# whose own run (not its fixtures) takes longer fails the session. Locally unset: nothing is checked.
_SLOW_LIMIT = float(os.environ.get("QUANTLAB_SLOW_LIMIT") or 0)
_too_slow: list[tuple[str, float]] = []

# Nothing is skipped quietly in CI (#332 item 59): the strongest guards (API shapes, sign-in, heavy reads, the module budget)
# need Postgres and skip without it, which would let a release through unchecked. CI sets QUANTLAB_NO_SKIPS: a skip whose
# reason is not below fails the session. Locally unset: a laptop without Postgres still runs the rest.
_NO_SKIPS = bool(os.environ.get("QUANTLAB_NO_SKIPS"))
ALLOWED_SKIPS = (
    "No legends/",          # the old code is on Allen's laptop only (tests/research/test_grading.py)
    "No CJK font",          # a chart test needs a Chinese font, which CI's runner lacks (tests/research/test_read_cli.py)
    "not a git checkout",   # repo-file rules outside a checkout
)
_skipped: list[tuple[str, str]] = []

# The tests leave the checkout as they found it (#332 item 67; #238: a test wrote into the repo's own folders). CI sets
# QUANTLAB_CLEAN_TREE: `git status` after the session must equal `git status` before. Locally unset: files change as you edit.
_CLEAN_TREE = bool(os.environ.get("QUANTLAB_CLEAN_TREE"))
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_tree_before: set[str] = set()


def _git_status() -> set[str]:
    out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=_REPO, capture_output=True,
                         text=True, check=True)
    return set(out.stdout.splitlines())


def pytest_sessionstart(session):
    if _CLEAN_TREE:
        _tree_before.update(_git_status())


def pytest_runtest_logreport(report):
    if _SLOW_LIMIT and report.when == "call" and report.duration > _SLOW_LIMIT \
            and "slow" not in report.keywords and "guard" not in report.keywords:
        _too_slow.append((report.nodeid, report.duration))
    if _NO_SKIPS and report.skipped and not hasattr(report, "wasxfail"):
        reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else str(report.longrepr)
        if not any(a in reason for a in ALLOWED_SKIPS):
            _skipped.append((report.nodeid, reason))


def pytest_sessionfinish(session, exitstatus):
    if _CLEAN_TREE and (changed := sorted(_git_status() ^ _tree_before)):
        lines = "\n".join(f"  {c}" for c in changed)
        print(f"\nThe tests changed the checkout (QUANTLAB_CLEAN_TREE). A test writes into the repo instead of tmp_path:\n{lines}")
        session.exitstatus = 1
    if _skipped:
        lines = "\n".join(f"  {n}: {r}" for n, r in _skipped)
        print(f"\n{len(_skipped)} test(s) were skipped, and QUANTLAB_NO_SKIPS says nothing may be (a skipped guard checks "
              f"nothing). Fix what is missing (Postgres: QUANTLAB_TEST_DATABASE_URL), or add the reason to ALLOWED_SKIPS in "
              f"tests/conftest.py with why:\n{lines}")
        session.exitstatus = 1
    if _too_slow:
        lines = "\n".join(f"  {s:5.1f} s  {n}" for n, s in _too_slow)
        print(f"\n{len(_too_slow)} unmarked test(s) took over {_SLOW_LIMIT:g} s. Mark each @pytest.mark.slow "
              f"(skipped by scripts/check.sh), or make it faster:\n{lines}")
        session.exitstatus = 1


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
        pytest.skip("No Postgres: set QUANTLAB_TEST_DATABASE_URL or install initdb")
    tmp = tempfile.mkdtemp(prefix="ql-pg-")              # keep the path short: Unix socket paths have a length limit
    data, sock = os.path.join(tmp, "data"), os.path.join(tmp, "s")
    os.mkdir(sock)
    env = {**os.environ, "LC_ALL": "C"}                  # macOS: postmaster refuses to start without a locale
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
    """The address of a brand-new database with no migrations run. For testing the migrations themselves."""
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
