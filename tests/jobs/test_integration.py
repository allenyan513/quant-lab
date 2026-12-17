"""The real implementation hooks up: real_deps runs a whole day on fake data, the result file is written
(and uploaded when there is a master) and can be read through /files.

It does not touch the real FMP: the grading day is chosen within the fake data's range, and the "data" step is judged by the real updated_through to be already updated, so it is skipped.
"""
from datetime import date
from pathlib import Path

import pytest

from quantlab.core.settings import Settings

pytestmark = pytest.mark.integration

AS_OF = date(2024, 11, 4)          # a Monday within the fake data's range; it is not in the daily grid (last 30 trading days), so the features must be computed


@pytest.fixture(params=["local", "origin"])
def settings(request, fresh_store, tmp_path):
    """local: the data directory is the source of truth. origin: the online shape, the data directory is an empty local cache, and the source of truth is in another directory (standing in for the bucket)."""
    if request.param == "local":
        return Settings(data_root=fresh_store.root, code_version="test")
    return Settings(data_root=tmp_path / "cache", mode="cloud", data_origin=str(fresh_store.root), code_version="test")


def test_real_deps_write_one_day(settings, monkeypatch):
    from fastapi.testclient import TestClient

    from quantlab.jobs import daily
    from quantlab.jobs.steps import real_deps
    app_mod = pytest.importorskip("quantlab.cloud.app")

    # daily results: the fake data has no model file for short_v1 (online it is in the bucket), so only long_12m runs (v5 in config)
    from quantlab.live import outputs
    long_only = [s for s in outputs.output_strategies() if s.id == "long_12m"]
    monkeypatch.setattr(outputs, "output_strategies", lambda: long_only)

    deps = real_deps(settings)
    out = daily.run(deps, as_of=AS_OF)
    assert out.state == "done", out.steps
    assert [(s["name"], s["state"]) for s in out.steps] == [
        ("data", "skipped"), ("features", "done"), ("results:long_12m", "done")]
    body = outputs.read(settings.data_root, "long_12m", AS_OF)                # the daily result was written into the data directory (also uploaded when there is a source of truth)
    assert body["version"] == "v5" and body["insights"]
    if settings.data_origin:
        assert (Path(settings.data_origin) / outputs.path("long_12m", AS_OF)).is_file()
    run = deps.runs.last_run("long_12m", AS_OF, "v5")
    assert run["status"] == "succeeded"                                                       # one run record for the results step
    if settings.data_origin:                                                                  # the records go to the source of truth too
        assert (Path(settings.data_origin) / "jobs" / "runs" / f"{AS_OF}.json").is_file()

    again = daily.run(deps, as_of=AS_OF)                                     # idempotent: the second run skips everything
    assert [s["state"] for s in again.steps] == ["skipped"] * 3

    if settings.data_origin:                                                  # the commit of the feature-table step advanced the source of truth
        from quantlab.data.store import Store
        origin, cache = Store(settings.data_origin), Store(settings.data_root)
        assert origin.version == cache.version and "daily pipeline" in origin.manifest["note"]
        years = {f.parent.name for f in (settings.data_root / "features").rglob("*.parquet")}
        # the features table downloaded only that year. When the daily result's algorithm looks for the "latest visible grading day" it peeks at the next year (only when backfilling past days;
        # on today's grading day the next year's file does not exist yet)
        assert years == {str(AS_OF.year), str(AS_OF.year + 1)} and len(origin.partitions("features")) > 2

    client = TestClient(app_mod.create_app(settings))
    assert client.get(f"/files/{outputs.path('long_12m', AS_OF)}").json() == body
