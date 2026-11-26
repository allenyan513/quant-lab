"""/v1 compared byte for byte with the old service (one of the acceptance checks for "the website changes not a
line").

tests/grades/legacy/responses.json holds the old service's real responses (legends/qc-lab code, not a line changed)
against the old database in seed.sql; see legacy/capture.py for how it was recorded. Here the same seed.sql is loaded
into a database migrated only to 004 (what the old production database looked like), then migrated to the latest
(005, 010, ..., what the production database goes through at takeover); the new service is started, the same
requests are sent and compared one by one: same status code, ETag, X-Published-Seq, Content-Type, and bodies
identical byte for byte once the agreed new fields are removed.
"""
import json
import shutil
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.core import db, settings

from .legacy.requests import CONDITIONAL, REQUESTS, differences, record

HERE = Path(__file__).parent / "legacy"

# intended differences: in the old service, removed from the new one by design
KNOWN = {"/tasks/grades": "the old service's scheduled-job endpoint (POST), gone in the new one: old returns 405, "
                          "new returns 404"}
NOT_FORMAT = ("036_",)       # data-only migration: once run, shadows' effective_to in /v1/models is no longer null,
                             # which is intended


@pytest.fixture(scope="module")
def legacy():
    return json.loads((HERE / "responses.json").read_text())


@pytest.fixture
def client(empty_pg, tmp_path):
    with db.connect(empty_pg) as c:           # UTC as on Neon, so timestamps are written byte for byte the same
        c.execute("do $$ begin execute format('alter database %I set timezone to ''UTC''', current_database()); end $$")
    old = tmp_path / "sql"
    old.mkdir()
    for p in sorted(db.SQL_DIR.glob("00[1-4]_*.sql")):
        shutil.copy(p, old / p.name)
    db.migrate(empty_pg, old)
    with db.connect(empty_pg) as c:
        c.execute((HERE / "seed.sql").read_text())
    full = tmp_path / "sql_full"                # 036 only changes data (ends the shadows still open), not the format: not run for the comparison
    full.mkdir()
    for p in sorted(db.SQL_DIR.glob("*.sql")):
        if not p.name.startswith(NOT_FORMAT):
            shutil.copy(p, full / p.name)
    applied = db.migrate(empty_pg, full)
    assert 5 in applied and 10 in applied
    return TestClient(create_app(settings.load({}), connect=partial(db.connect, empty_pg), migrate=False))


def test_every_request_matches_the_old_service(client, legacy):
    assert set(legacy) == set(REQUESTS) | {f"{p} If-None-Match" for p, _, _ in CONDITIONAL}
    problems = {}
    for path in REQUESTS:
        r = client.get(path)
        diff = differences(path, legacy[path], record(r.status_code, r.headers, r.content))
        if diff and path not in KNOWN:
            problems[path] = diff
    for path, _, _ in CONDITIONAL:
        etag = client.get(path).headers.get("etag")
        r = client.get(path, headers={"If-None-Match": etag})
        key = f"{path} If-None-Match"
        diff = differences(key, legacy[key], record(r.status_code, r.headers, r.content))
        if diff:
            problems[key] = diff
    assert problems == {}


def test_known_differences_are_what_we_think(client, legacy):
    assert legacy["/tasks/grades"]["status"] == 405 and client.get("/tasks/grades").status_code == 404


def test_new_fields_are_there(client):
    """The new fields are really there: the model's product (all old records are grades), model_file; the run's
    code_version, data_version."""
    m = client.get("/v1/models").json()["models"][0]
    assert list(m)[-3:] == ["product", "model_file", "assignments"] and m["product"] == "grades"
    run = client.get("/v1/runs").json()["runs"][0]
    assert list(run)[-2:] == ["code_version", "data_version"] and run["code_version"] is None

