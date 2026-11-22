"""服务端回补因子表（quantlab/jobs/features.py）：在数据的拷贝上算、写进数据目录、拿流水线的锁。"""
from datetime import date

import pytest

from quantlab.core.settings import Settings
from quantlab.data import sync
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.factors.api import build_features
from quantlab.jobs import features as F


def _settings(store):
    return Settings(data_root=store.root, code_version="t")


def test_backfill_on_a_work_copy_writes_the_target(fresh_store, connect, tmp_path, monkeypatch):
    """在拷贝上算（拷贝里只有 core 层的表），写进数据目录：值和直接在数据目录上算的一样；月初那天也有月度网格。"""
    monkeypatch.setattr(F, "WORK", tmp_path / "work")
    first, last = date(2024, 12, 2), date(2024, 12, 6)
    want = build_features(DataPortal(fresh_store), [first], grid="D").set_index("sid")
    out = F.backfill(_settings(fresh_store), connect, first, last, remote=sync.LocalRemote(fresh_store.root))
    assert out["state"] == "done" and out["days"] == 5 and out["first"] == first
    assert not Store(tmp_path / "work").has("features")                              # 拷贝里只有 core 层
    store = Store(fresh_store.root)
    assert store.version == out["version"] != fresh_store.version
    got = DataPortal(store).features(on=first, grid="D", only_universe=False)
    assert "rsi_14" in got.columns
    cols = ["roic", "rsi_14", "volume_5d", "log_cap"]
    assert got[cols].round(10).equals(want[cols].round(10))
    month = DataPortal(store).features(on=first, grid="M", only_universe=False)
    assert len(month) == len(got)


def test_backfill_waits_for_the_pipeline_and_limits_the_range(fresh_store, connect):
    from quantlab.core.db import advisory_lock
    from quantlab.jobs.daily import PIPELINE_LOCK
    with connect() as other, advisory_lock(other, PIPELINE_LOCK) as got:
        assert got
        assert F.backfill(_settings(fresh_store), connect, date(2024, 12, 2), date(2024, 12, 3))["state"] == "busy"
    assert Store(fresh_store.root).version == fresh_store.version
    with pytest.raises(ValueError, match="一次最多"):
        F.backfill(_settings(fresh_store), connect, date(2023, 1, 1), date(2024, 12, 31))
    assert F.backfill(_settings(fresh_store), connect, date(2026, 1, 2), date(2026, 1, 5))["state"] == "empty"


def test_task_endpoint(fresh_store, pg, monkeypatch):
    """POST /tasks/features：参数是 from、to；太长是 400。"""
    from fastapi.testclient import TestClient

    from quantlab.api.app import create_app
    from quantlab.core import settings as S
    s = S.load({"QUANTLAB_DATA": str(fresh_store.root), "QCLAB_DATABASE_URL": pg, "QUANTLAB_CODE_VERSION": "t"})
    c = TestClient(create_app(s, migrate=False))
    r = c.post("/tasks/features?from=2024-12-02&to=2024-12-03")
    assert r.status_code == 200 and r.json()["state"] == "done" and r.json()["days"] == 2
    assert c.post("/tasks/features?from=2022-01-01&to=2024-12-31").status_code == 400
