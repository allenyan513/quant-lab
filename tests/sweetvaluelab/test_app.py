"""create_app 的装配。"""


from quantlab.api import app as app_mod


def test_module_level_app_is_lazy(monkeypatch):
    built = []
    monkeypatch.setattr(app_mod, "create_app", lambda: built.append(1) or "APP")
    monkeypatch.delitem(app_mod.__dict__, "app", raising=False)
    try:
        assert built == [] and app_mod.app == "APP" and built == [1]
    finally:
        app_mod.__dict__.pop("app", None)                                  # 别把假的 app 留给后面的测试
