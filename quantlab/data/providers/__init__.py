"""Data providers: each turns one data source into rows of QuantLab's tables (base.py says how).

SOURCES names the sources `ql data update --source` accepts (a source's module is imported only when it is used). The
first load records its choice in <data>/source.json; every later update of that data asks the same source.
memory.py serves another QuantLab data directory: the reference adapter, used by the tests.
"""
import importlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

from quantlab.core.errors import QuantLabError
from quantlab.core.settings import Settings

if TYPE_CHECKING:                   # base.py loads pandas; `ql` reads SOURCES for its help without it
    from quantlab.data.providers.base import Provider

DEFAULT = "fmp"
SOURCES = {                         # name -> (module, class)
    "fmp": ("quantlab.data.providers.fmp.provider", "FmpProvider"),
}
RECORD = "source.json"              # beside the data: {"source": name}


def connect(settings: Settings, name: str | None = None, *, budget: bool = True) -> "Provider":
    """The provider for source `name` (default: the one data/ was loaded from, else FMP), set up from settings (its key,
    its rate). budget=False: no daily traffic limit, for a first load."""
    name = name or recorded(settings) or DEFAULT
    if name not in SOURCES:
        raise QuantLabError(f"Unknown data source {name!r}", fix=f"use one of: {', '.join(sorted(SOURCES))}")
    module, cls = SOURCES[name]
    return getattr(importlib.import_module(module), cls).from_settings(settings, budget=budget)


def recorded(settings: Settings) -> str | None:
    """The source data/ was loaded from, or None (not loaded yet, or loaded before sources were recorded: FMP)."""
    path = Path(settings.data_root) / RECORD
    return json.loads(path.read_text())["source"] if path.exists() else None


def record(settings: Settings, name: str) -> None:
    path = Path(settings.data_root) / RECORD
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source": name}) + "\n")
