"""Where things live. One repo: the research data is in data/, qf's own
store in data/qf/ (QF_DATA_DIR moves it)."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STORE = Path(os.environ.get("QF_DATA_DIR", DATA / "qf"))
REGISTRY = Path(os.environ.get("QF_REGISTRY", ROOT / "registry"))
LEDGER = Path(os.environ.get("QF_LEDGER", ROOT / "ledger"))
