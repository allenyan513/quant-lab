"""真实现能接上：real_deps 用假数据、测试库跑完整的一天，/v1/feed 里出现这一天。

不碰真实的 FMP：评级日选在假数据的范围里，"数据"一步按真实的 updated_through 判断为已经更新到了，跳过。
"""
from datetime import date
from pathlib import Path

import pytest

from quantlab.core.settings import Settings
from quantlab.sweetvaluelab import admin
from quantlab.sweetvaluelab import job as job_mod

pytestmark = pytest.mark.integration

AS_OF = date(2024, 11, 4)          # 假数据范围内的一个周一；每日网格（最后 30 个交易日）里没有它，所以要现算因子


@pytest.fixture(params=["local", "origin"])
def settings(request, fresh_store, pg, tmp_path):
    """local：数据目录就是正本。origin：线上的样子，数据目录是空的本地缓存，正本在另一个目录（代替桶）。"""
    if request.param == "local":
        return Settings(data_root=fresh_store.root, database_url=pg, code_version="test")
    return Settings(data_root=tmp_path / "cache", data_origin=str(fresh_store.root), database_url=pg, code_version="test")


def test_real_deps_publish_one_day(settings, connect, monkeypatch):
    from fastapi.testclient import TestClient

    from quantlab.jobs import daily
    from quantlab.jobs.steps import real_deps
    app_mod = pytest.importorskip("quantlab.api.app")

    # 假数据只有 80 家公司，过不了 validate 里"股票池 1,500–3,500 只"那条。别的检查照常
    monkeypatch.setattr(job_mod, "validate", lambda body, previous=None, **kw: [])
    with connect() as conn:
        for version in ("v5",):
            admin.add_model(conn, version, "grades", 2, "us_top3000_adv1m", f"集成测试 {version}", None)
        admin.release(conn, "v5", AS_OF, "test")

    # 每日结果：假数据里没有 short_v1 的模型文件（线上在桶里），只跑 long_12m（config 里的 v5）
    from quantlab import outputs
    long_only = [s for s in outputs.live_strategies() if s.id == "long_12m"]
    monkeypatch.setattr(outputs, "live_strategies", lambda: long_only)

    deps = real_deps(settings)
    out = daily.run(deps, as_of=AS_OF)
    assert out.state == "done", out.steps
    assert [(s["name"], s["state"]) for s in out.steps] == [
        ("data", "skipped"), ("suspects", "done"), ("features", "done"), ("companies", "done"),
        ("coverage", "done"), ("results:long_12m", "done"), ("grades:v5", "published"),
        ("scores", "done")]                                                   # 假数据里早些的发布：答案揭晓了
    body = outputs.read(settings.data_root, "long_12m", AS_OF)                # 每日结果写进了数据目录（有正本的也传了上去）
    assert body["version"] == "v5" and body["insights"]
    if settings.data_origin:
        assert (Path(settings.data_origin) / outputs.path("long_12m", AS_OF)).is_file()
    with connect() as conn:                                                   # 复核页的可疑值算好存进了库
        assert {r["kind"] for r in conn.execute("select kind from data_flags").fetchall()} == {"cap", "price"}
        assert conn.execute("select as_of from company_snapshots").fetchone()["as_of"] == AS_OF   # 评级表的公司信息
        assert conn.execute("select count(*) as n from factor_coverage").fetchone()["n"] == 1      # 因子覆盖率

    again = daily.run(deps, as_of=AS_OF)                                     # 幂等：第二次全部跳过（因子表换了版本，可疑值不用重算）
    assert [s["state"] for s in again.steps] == ["skipped"] * 8

    if settings.data_origin:                                                  # 因子表那一步的提交推进了正本
        from quantlab.data.store import Store
        origin, cache = Store(settings.data_origin), Store(settings.data_root)
        assert origin.version == cache.version and "daily pipeline" in origin.manifest["note"]
        years = {f.parent.name for f in (settings.data_root / "features").rglob("*.parquet")}
        # 因子表只下载了那一年。每日结果的算法找"可见的最新评级日"时从下一年往前看一眼（只在补过去的日子时会碰到下一年；
        # 给今天评级时下一年的文件还不存在）
        assert years == {str(AS_OF.year), str(AS_OF.year + 1)} and len(origin.partitions("features")) > 2

    client = TestClient(app_mod.create_app(settings, connect=connect, migrate=False))
    feed = client.get("/v1/feed", params={"after": 0}).json()
    assert any(str(r["as_of"]) == AS_OF.isoformat() and r["model_version"] == "v5" for r in feed["items"]), feed
