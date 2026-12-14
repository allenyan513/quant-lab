"""Data providers: each turns one data source into rows of QuantLab's tables (base.py says how).

SOURCES names the sources `ql data update --source` accepts. A source's module is imported only when it is used.
memory.py serves another QuantLab data directory: the reference adapter, used by the tests.
"""
import importlib

from quantlab.core.errors import QuantLabError
from quantlab.core.settings import Settings
from quantlab.data.providers.base import Provider

DEFAULT = "fmp"
SOURCES = {                         # name -> (module, class)
    "fmp": ("quantlab.data.providers.fmp.provider", "FmpProvider"),
}


def connect(settings: Settings, name: str = DEFAULT, *, budget: bool = True) -> Provider:
    """The provider for source `name`, set up from settings (its key, its rate). budget=False: no daily traffic limit,
    for a first load."""
    if name not in SOURCES:
        raise QuantLabError(f"Unknown data source {name!r}", fix=f"use one of: {', '.join(sorted(SOURCES))}")
    module, cls = SOURCES[name]
    return getattr(importlib.import_module(module), cls).from_settings(settings, budget=budget)
