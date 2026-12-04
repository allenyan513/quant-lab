"""Models: the rule a scoring model follows and where the platform finds one. No model lives here (2026-12-03).

A model belongs to the strategy that uses it: strategies/<name>/model_<version>.py, next to main.py, so a change to the model
changes that strategy's code fingerprint. The module has VERSION (equal to the <version> in its file name), PRODUCT, SCHEMA,
UNIVERSE, FEATURES, DESCRIPTION and a function score(x) -> (score, reason).

    get(version)              find the module by the external model_version; raises KeyError if not found
    all_versions(product)     all versions (optionally for one product only)

A version is published in the daily results (model_version), so it is unique across all strategies. Models only score; the
strategies turn the scores into insights and the daily results (quantlab/live/outputs.py). PRODUCT is only a label of which line
a version belongs to (grades = 12-month ranking, grades_short = 7-day signal). A model trained into a file scores with
quantlab/models/trained.py. Adding a model = adding a file in a strategy folder; nothing here needs to change.
"""
import importlib.util
import sys
from functools import cache
from pathlib import Path
from types import ModuleType

REQUIRED = ("VERSION", "PRODUCT", "SCHEMA", "UNIVERSE", "FEATURES", "DESCRIPTION", "score")


def _strategies() -> Path:
    from quantlab.core.settings import REPO
    return REPO / "strategies"


@cache
def _index() -> dict[str, ModuleType]:
    out: dict[str, ModuleType] = {}
    for file in sorted(_strategies().glob("*/model_*.py")):
        module = _import(file)
        missing = [a for a in REQUIRED if not hasattr(module, a)]
        if missing:
            raise ValueError(f"Model {file} is missing {missing}")
        if f"model_{module.VERSION}" != file.stem:
            raise ValueError(f"Model {file} has VERSION {module.VERSION!r}: the file must be named model_{module.VERSION}.py")
        if module.VERSION in out:
            raise ValueError(f"Model version {module.VERSION} is defined twice: {out[module.VERSION].__file__} and {file}")
        out[module.VERSION] = module
    return out


def _import(file: Path) -> ModuleType:
    """Import a strategy's model file under a name of its own (quantlab.models.<strategy>.<file>), so it never clashes with
    the same file imported by the strategy's main.py while a backtest runs (quantlab/engine/api.py)."""
    name = f"{__name__}.{file.parent.name}.{file.stem}"
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def get(version: str) -> ModuleType:
    """Find the model module by version. Raises KeyError if not found."""
    try:
        return _index()[version]
    except KeyError:
        raise KeyError(f"No model {version!r}; available: {all_versions()}") from None


def all_versions(product: str | None = None) -> list[str]:
    """All model versions, sorted by version. If product is given, only that product's (grades = 12-month ranking or grades_short = 7-day signal)."""
    return sorted(v for v, m in _index().items() if product is None or m.PRODUCT == product)
