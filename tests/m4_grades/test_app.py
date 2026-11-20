"""create_app 的装配（契约 K15）：没有 quantlab.api.internal（M6）时挂旧控制台；有时调它的 mount；
QUANTLAB_CONSOLE=legacy 时即使有也挂旧控制台。"""
import sys
import types

import pytest
from fastapi.testclient import TestClient

from quantlab.api import app as app_mod
from quantlab.core import settings


@pytest.fixture
def fake_internal(monkeypatch):
    mod = types.ModuleType("quantlab.api.internal")
    mod.calls = []

    def mount(app, s, connect):
        mod.calls.append((s, connect))

        @app.get("/console")
        def new_console():
            return {"new": True}

    mod.mount = mount
    monkeypatch.setitem(sys.modules, "quantlab.api.internal", mod)
    return mod


def _connect():
    raise AssertionError("这个测试不该连数据库")


def test_legacy_console_without_internal(monkeypatch):
    monkeypatch.setattr(app_mod, "_internal", lambda: None)        # M6 合并之后包是在的：这里模拟"没有"
    c = TestClient(app_mod.create_app(settings.load({}), connect=_connect, migrate=False), follow_redirects=False)
    assert c.get("/console/login").status_code == 200


def test_internal_mounts_when_present(fake_internal):
    connect = _connect
    c = TestClient(app_mod.create_app(settings.load({}), connect=connect, migrate=False), follow_redirects=False)
    assert len(fake_internal.calls) == 1 and fake_internal.calls[0][1] is connect
    assert c.get("/console").json() == {"new": True}
    assert c.get("/console/login").status_code == 404                     # 旧控制台没挂


def test_legacy_setting_keeps_the_old_console(fake_internal):
    c = TestClient(app_mod.create_app(settings.load({"QUANTLAB_CONSOLE": "legacy"}), connect=_connect, migrate=False))
    assert fake_internal.calls == [] and c.get("/console/login").status_code == 200


def test_module_level_app_is_lazy(monkeypatch):
    built = []
    monkeypatch.setattr(app_mod, "create_app", lambda: built.append(1) or "APP")
    monkeypatch.delitem(app_mod.__dict__, "app", raising=False)
    try:
        assert built == [] and app_mod.app == "APP" and built == [1]
    finally:
        app_mod.__dict__.pop("app", None)                                  # 别把假的 app 留给后面的测试
