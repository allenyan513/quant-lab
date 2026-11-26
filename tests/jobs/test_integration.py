"""The real implementation hooks up: real_deps runs a whole day on fake data and a test database, and that day appears in /v1/feed.

It does not touch the real FMP: the rating day is chosen within the fake data's range, and the "data" step is judged by the real updated_through to be already updated, so it is skipped.
"""
from datetime import date
from pathlib import Path

import pytest

from quantlab.core.settings import Settings
from quantlab.sweetvaluelab import admin
from quantlab.sweetvaluelab import job as job_mod

pytestmark = pytest.mark.integration

AS_OF = date(2024, 11, 4)          # a Monday within the fake data's range; it is not in the daily grid (last 30 trading days), so the features must be computed


@pytest.fixture(params=["local", "origin"])
def settings(request, fresh_store, pg, tmp_path):
    """local: the data directory is the source of truth. origin: the online shape, the data directory is an empty local cache, and the source of truth is in another directory (standing in for the bucket)."""
    if request.param == "local":
        return Settings(data_root=fresh_store.root, database_url=pg, code_version="test")
    return Settings(data_root=tmp_path / "cache", data_origin=str(fresh_store.root), database_url=pg, code_version="test")


def test_real_deps_publish_one_day(settings, connect, monkeypatch):
    from fastapi.testclient import TestClient

    from quantlab.jobs import daily
    from quantlab.jobs.steps import real_deps
    app_mod = pytest.importorskip("quantlab.api.app")

    # the fake data has only 80 companies, which cannot pass the "universe 1,500-3,500" check in validate. The other checks run as usual
    monkeypatch.setattr(job_mod, "validate", lambda body, previous=None, **kw: [])
    with connect() as conn:
        for version in ("v5",):
            admin.add_model(conn, version, "grades", 2, "us_top3000_adv1m", f"integration test {version}", None)
        admin.release(conn, "v5", AS_OF, "test")

    # daily results: the fake data has no model file for short_v1 (online it is in the bucket), so only long_12m runs (v5 in config)
    from quantlab import outputs
    long_only = [s for s in outputs.live_strategies() if s.id == "long_12m"]
    monkeypatch.setattr(outputs, "live_strategies", lambda: long_only)

    deps = real_deps(settings)
    out = daily.run(deps, as_of=AS_OF)
    assert out.state == "done", out.steps
    assert [(s["name"], s["state"]) for s in out.steps] == [
        ("data", "skipped"), ("suspects", "done"), ("features", "done"), ("companies", "done"),
        ("coverage", "done"), ("results:long_12m", "done"), ("grades:v5", "published"),
        ("scores", "done")]                                                   # an earlier publish in the fake data: its answers are revealed
    body = outputs.read(settings.data_root, "long_12m", AS_OF)                # the daily result was written into the data directory (also uploaded when there is a source of truth)
    assert body["version"] == "v5" and body["insights"]
    if settings.data_origin:
        assert (Path(settings.data_origin) / outputs.path("long_12m", AS_OF)).is_file()
    with connect() as conn:                                                   # the suspicious values of the review page were computed and stored in the database
        assert {r["kind"] for r in conn.execute("select kind from data_flags").fetchall()} == {"cap", "price"}
        assert conn.execute("select as_of from company_snapshots").fetchone()["as_of"] == AS_OF   # company info of the grade table
        assert conn.execute("select count(*) as n from factor_coverage").fetchone()["n"] == 1      # factor coverage

    again = daily.run(deps, as_of=AS_OF)                                     # idempotent: the second run skips everything (the feature table changed version, suspicious values need no recompute)
    assert [s["state"] for s in again.steps] == ["skipped"] * 8

    if settings.data_origin:                                                  # the commit of the feature-table step advanced the source of truth
        from quantlab.data.store import Store
        origin, cache = Store(settings.data_origin), Store(settings.data_root)
        assert origin.version == cache.version and "daily pipeline" in origin.manifest["note"]
        years = {f.parent.name for f in (settings.data_root / "features").rglob("*.parquet")}
        # the feature table downloaded only that year. When the daily result's algorithm looks for the "latest visible rating day" it peeks at the next year (only when backfilling past days;
        # when rating today the next year's file does not exist yet)
        assert years == {str(AS_OF.year), str(AS_OF.year + 1)} and len(origin.partitions("features")) > 2

    client = TestClient(app_mod.create_app(settings, connect=connect, migrate=False))
    feed = client.get("/v1/feed", params={"after": 0}).json()
    assert any(str(r["as_of"]) == AS_OF.isoformat() and r["model_version"] == "v5" for r in feed["items"]), feed
