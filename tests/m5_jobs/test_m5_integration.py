"""真实现能接上（M5 文档第 11 节最后几条）：real_deps 用假数据、测试库跑完整的一天，/v1/feed 里出现这一天。

要别的里程碑都合并之后才能跑：M4（quantlab.products、quantlab.api）还没进 dev 时整个文件跳过。
不碰真实的 FMP：评级日选在假数据的范围里，"数据"一步按真实的 updated_through 判断为已经更新到了，跳过。
"""
from datetime import date

import pytest

from quantlab.core.settings import Settings

pytestmark = pytest.mark.integration
job_mod = pytest.importorskip("quantlab.products.grades.job", reason="M4 还没合进来")
admin = pytest.importorskip("quantlab.products.grades.admin", reason="M4 还没合进来")

AS_OF = date(2024, 11, 4)          # 假数据范围内的一个周一；每日网格（最后 30 个交易日）里没有它，所以要现算因子


@pytest.fixture
def settings(fresh_store, pg):
    return Settings(data_root=fresh_store.root, database_url=pg, code_version="test")


def test_real_deps_publish_one_day(settings, connect, monkeypatch):
    from fastapi.testclient import TestClient

    from quantlab.jobs import daily
    from quantlab.jobs.steps import real_deps
    app_mod = pytest.importorskip("quantlab.api.app")

    # 假数据只有 80 家公司，过不了 validate 里"股票池 1,500–3,500 只"那条。别的检查照常
    monkeypatch.setattr(job_mod, "validate", lambda body, previous=None, **kw: [])
    with connect() as conn:
        for version in ("v5", "v4"):
            admin.add_model(conn, version, "grades", 2, "us_top3000_adv1m", f"集成测试 {version}", None)
        admin.set_primary(conn, "v5", AS_OF, "test")
        admin.add_shadow(conn, "v4", AS_OF, "test")

    deps = real_deps(settings)
    out = daily.run(deps, as_of=AS_OF)
    assert out.state == "done", out.steps
    assert [(s["name"], s["state"]) for s in out.steps] == [
        ("data", "skipped"), ("features", "done"), ("grades:v5", "published"), ("grades:v4", "published")]

    again = daily.run(deps, as_of=AS_OF)                                     # 幂等：第二次全部跳过
    assert [s["state"] for s in again.steps] == ["skipped", "skipped", "skipped", "skipped"]

    client = TestClient(app_mod.create_app(settings, connect=connect, migrate=False))
    feed = client.get("/v1/feed", params={"after": 0}).json()
    assert any(str(r["as_of"]) == AS_OF.isoformat() and r["model_version"] == "v5" for r in feed["items"]), feed
