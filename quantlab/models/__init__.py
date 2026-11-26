"""Models. A model is a module in this package, with VERSION, PRODUCT, SCHEMA, UNIVERSE, FEATURES, DESCRIPTION
and a pure function score(x) -> (score, reason).

    get(version)              find the module by the external model_version; raises KeyError if not found
    all_versions(product)     all versions (optionally for one product only)

Models only score: grading and publishing are in quantlab/sweetvaluelab/. Adding a model = adding a module in this package; nothing here needs to change.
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
            continue                                    # not a model (e.g. a shared utility module)
        missing = [a for a in REQUIRED if not hasattr(module, a)]
        if missing:
            raise ValueError(f"Model {module.__name__} is missing {missing}")
        if module.VERSION in out:
            raise ValueError(f"Model version {module.VERSION} is defined twice: {out[module.VERSION].__name__} and {module.__name__}")
        out[module.VERSION] = module
    return out


def get(version: str) -> ModuleType:
    """Find the model module by version. Raises KeyError if not found."""
    try:
        return _index()[version]
    except KeyError:
        raise KeyError(f"No model {version!r}; available: {all_versions()}") from None


def all_versions(product: str | None = None) -> list[str]:
    """All model versions, sorted by version. If product is given, only that product's (grades or grades_short)."""
    return sorted(v for v, m in _index().items() if product is None or m.PRODUCT == product)
