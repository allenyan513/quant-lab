"""Fixtures of the console API tests: a fake data directory (a copy of make_store) + a migrated temporary Postgres + seed_database,
plus check results, security-mapping issues and one study, then the internal API is mounted on a FastAPI app.

    world     one shared for the whole test session (for read-only tests)
    fresh     one per test (for tests that write)

"Now" is set to noon of the last rating day of the fake data.
"""
import shutil
import uuid
from dataclasses import dataclass, replace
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

SETTINGS_KEYS = ("api_token", "neon_auth_url", "invite_code", "admin_emails")


@dataclass
class World:
    root: Path
    url: str
    store: Store
    last_day: date
    connect: object
    settings: Settings

    def app(self, static: Path | None = None, **changes) -> FastAPI:
        settings = replace(self.settings, **{k: v for k, v in changes.items() if k in SETTINGS_KEYS})
        p = real_providers(settings, self.connect)
        verifier = changes.pop("verifier", None)             # JWT verifier (identity.NeonVerifier), no connection to Neon
        over = {"now": lambda: datetime.combine(self.last_day, time(12), NY)}
        over.update({k: v for k, v in changes.items() if k not in SETTINGS_KEYS})
        p = replace(p, **over)
        app = FastAPI()
        kwargs = {"static": static} if static else {}
        mount(app, settings, self.connect, p, verifier=verifier, **kwargs)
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
    from quantlab.sweetvaluelab.testing import seed_database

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
        quality.record_checks(conn, day, [quality.CheckResult("prices.coverage", "block", True, "every security has a price"),
                                          quality.CheckResult("caps.suspects", "warn", False, "2 suspect market cap stretches")],
                              store.version)
        quality.record_issues(conn, [{"kind": "new_security", "sid": None, "detail": {"symbol": "NEWCO"}}])
        for i, d in enumerate(conn.execute("select distinct as_of from job_runs where product = 'grades' "
                                           "order by as_of").fetchall()):   # version scores: a few fake rows (answers not revealed yet)
            conn.execute("insert into version_scores (product, model_version, as_of, horizon, live, in_sample, n, rank_ic, "
                         "grade_ret, beat, spy_ret) values ('grades', 'v4', %s, 21, %s, false, 60, %s, "
                         "'{\"S\": 0.03, \"D\": -0.01, \"all\": 0.01}', '{\"S\": 0.6, \"all\": 0.5}', 0.01)",
                         (d["as_of"], i % 2 == 0, 0.01 * i))
        from quantlab.engine import registry  # a registered strategy and its two backtests
        registry.register(conn, "news_test", "News sentiment (test)", "Picks stocks by news sentiment", "Member A", "a@example.com")
        for k, (status, annual) in enumerate((("completed", "8.10%"), ("failed", None))):
            experiments.record_start(conn, {"run_id": f"20250201T12000{k}-news{k:02d}", "kind": "backtest",
                                            "name": "news_test", "params": {"start": "2020-01-01", "params": {"top": "20"}},
                                            "code_version": "abc1234", "where": "local", "status": "running",
                                            "started_at": f"2025-02-0{k + 1}T12:00:00Z"})
            stats = {"Annual Return": annual, "Sharpe Ratio": "0.80", "Max Drawdown": "-20.00%"} if annual else {}
            experiments.record_finish(conn, f"20250201T12000{k}-news{k:02d}", status,
                                      {"statistics": stats, "engine": registry.engine_fingerprint() if annual else "0ld0ld0ld0ld"},
                                      None if annual else "ValueError('on purpose')")
            if annual:
                registry.save_curve(conn, f"20250201T12000{k}-news{k:02d}", {
                    "dates": ["2020-01-02", "2020-01-03"], "strategy": [1.0, 1.01], "benchmark": [1.0, 1.005]})
    params = {"factor": "roic", "horizon": 12, "grid": "M", "negate": False}
    with experiments.study("single_factor", params, store=store, settings=settings, connect=connect) as run:
        d = load_panel(store, horizons=(12,), grid="M", columns=["roic"])
        run.save_evaluation(to_evaluation(evaluate(d, d["roic"], horizon=12), "M"))
    return World(root, url, store, last, connect, settings)


@pytest.fixture(scope="session")
def world(store, pg_server, tmp_path_factory) -> World:
    return build_world(store, tmp_path_factory.mktemp("m6") / "data", pg_server)


@pytest.fixture
def fresh(store, pg_server, tmp_path) -> World:
    return build_world(store, tmp_path / "data", pg_server, days=3)
