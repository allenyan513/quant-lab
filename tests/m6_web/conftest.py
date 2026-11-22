"""M6 的测试夹具：假数据目录（M0 的 make_store 的副本）+ 迁移好的临时 Postgres + seed_database，
外加检查结果、证券对照的问题、一次研究，然后把内部接口挂到一个 FastAPI 上。

    world     整个测试会话共用一份（只读的测试用）
    fresh     每个测试一份（写操作的测试用）

"现在"定在假数据最后一个评级日的中午；launch / job_status 换成记录调用的假函数。
"""
import shutil
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from functools import partial
from pathlib import Path

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantlab.api.internal import mount
from quantlab.api.internal.providers import real_providers
from quantlab.core import NY
from quantlab.core import db as db_mod
from quantlab.core.settings import Settings
from quantlab.data.store import Store

SETTINGS_KEYS = ("api_token", "admin_email", "admin_password", "edge_secret")


@dataclass
class FakeJobs:
    calls: list = field(default_factory=list)

    def launch(self, kind, args):
        self.calls.append((kind, list(args)))
        return f"exec-{len(self.calls)}"

    def status(self, execution):
        return "running" if execution.startswith("exec-") else "unknown"


@dataclass
class World:
    root: Path
    url: str
    store: Store
    last_day: date
    connect: object
    settings: Settings
    jobs: FakeJobs

    def app(self, static: Path | None = None, **changes) -> FastAPI:
        settings = replace(self.settings, **{k: v for k, v in changes.items() if k in SETTINGS_KEYS})
        p = real_providers(settings, self.connect)
        over = {"now": lambda: datetime.combine(self.last_day, time(12), NY), "launch": self.jobs.launch,
                "job_status": self.jobs.status, "can_launch": lambda: True}
        over.update({k: v for k, v in changes.items() if k not in SETTINGS_KEYS})
        p = replace(p, **over)
        app = FastAPI()
        kwargs = {"static": static} if static else {}
        mount(app, settings, self.connect, p, **kwargs)
        return app

    def client(self, **changes) -> TestClient:
        return TestClient(self.app(**changes))


def _new_db(server: str) -> str:
    name = "m6_" + uuid.uuid4().hex[:10]
    with psycopg.connect(server, autocommit=True) as c:
        c.execute(f"create database {name}")
    if "?" in server:
        base, query = server.split("?", 1)
        return f"{base.rsplit('/', 1)[0]}/{name}?{query}"
    return f"{server.rsplit('/', 1)[0]}/{name}"


def build_world(source: Store, root: Path, server: str, days: int = 6) -> World:
    from quantlab.data import quality
    from quantlab.research import experiments
    from quantlab.research.grading import evaluate, to_evaluation
    from quantlab.research.panel import load_panel
    from quantlab.testing.fixtures import seed_database

    shutil.copytree(source.root, root)
    store = Store(root)
    url = _new_db(server)
    db_mod.migrate(url)
    connect = partial(db_mod.connect, url)
    settings = Settings(data_root=root, database_url=url, code_version="test")
    with connect() as conn:
        seed_database(conn, store, days=days)
        last = conn.execute("select max(as_of) as d from job_runs where product = 'grades'").fetchone()["d"]
        day = date.fromisoformat(store.info("calendar")["max_date"])
        quality.record_checks(conn, day, [quality.CheckResult("prices.coverage", "block", True, "全部有价格"),
                                          quality.CheckResult("caps.suspects", "warn", False, "有 2 段可疑市值")],
                              store.version)
        quality.record_issues(conn, [{"kind": "new_security", "sid": None, "detail": {"symbol": "NEWCO"}}])
    params = {"factor": "roic", "horizon": 12, "grid": "M", "negate": False}
    with experiments.study("single_factor", params, store=store, settings=settings, connect=connect) as run:
        d = load_panel(store, horizons=(12,), grid="M", columns=["roic"])
        run.save_evaluation(to_evaluation(evaluate(d, d["roic"], horizon=12), "M"))
    return World(root, url, store, last, connect, settings, FakeJobs())


@pytest.fixture(scope="session")
def world(store, pg_server, tmp_path_factory) -> World:
    return build_world(store, tmp_path_factory.mktemp("m6") / "data", pg_server)


@pytest.fixture
def fresh(store, pg_server, tmp_path) -> World:
    return build_world(store, tmp_path / "data", pg_server, days=3)
