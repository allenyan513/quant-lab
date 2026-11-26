"""模型。一个模型是本包里的一个模块，带 VERSION、PRODUCT、SCHEMA、UNIVERSE、FEATURES、DESCRIPTION
和纯函数 score(x) -> (分数, 原因)。

    get(version)              按对外的 model_version 找模块；找不到抛 KeyError
    all_versions(product)     全部版本（可以只看一个产品）

模型只管打分：分档、发布在 quantlab/sweetvaluelab/。加模型 = 在本包里加一个模块，不用改这里。
"""
import importlib
import pkgutil
from functools import cache
from types import ModuleType

REQUIRED = ("VERSION", "PRODUCT", "SCHEMA", "UNIVERSE", "FEATURES", "DESCRIPTION", "score")


@cache
def _index() -> dict[str, ModuleType]:
    out: dict[str, ModuleType] = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        if not hasattr(module, "VERSION"):
            continue                                    # 不是模型（比如共用的工具模块）
        missing = [a for a in REQUIRED if not hasattr(module, a)]
        if missing:
            raise ValueError(f"Model {module.__name__} is missing {missing}")
        if module.VERSION in out:
            raise ValueError(f"Model version {module.VERSION} is defined twice: {out[module.VERSION].__name__} and {module.__name__}")
        out[module.VERSION] = module
    return out


def get(version: str) -> ModuleType:
    """按版本号找模型模块。找不到抛 KeyError。"""
    try:
        return _index()[version]
    except KeyError:
        raise KeyError(f"No model {version!r}; available: {all_versions()}") from None


def all_versions(product: str | None = None) -> list[str]:
    """全部模型版本，按版本号排序。product 给了就只要这个产品（grades 或 grades_short）的。"""
    return sorted(v for v, m in _index().items() if product is None or m.PRODUCT == product)
