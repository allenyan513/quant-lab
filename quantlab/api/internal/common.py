"""Small helpers shared by the endpoint modules: turn DataFrames and database rows into something JSON can hold, read run directories, paging parameters."""
from __future__ import annotations

import json
import math
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg
from fastapi import HTTPException

from .providers import Unavailable

if TYPE_CHECKING:
    import pandas as pd


def save_if_allowed(connect, save) -> bool:
    """Store a result computed on the spot in the API back into the database (read directly next time). When connected as the member account (qclab_member, which can only read these tables) it cannot be stored, which is fine:
    this time the computed result is still returned, and it is computed again next time. Returns whether it was stored."""
    try:
        with connect() as conn:
            save(conn)
        return True
    except psycopg.errors.InsufficientPrivilege:
        return False


RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")


def plain(v):
    """A value -> something JSON can hold: Timestamp becomes a date or time string, NaN becomes None, numpy numbers become Python numbers."""
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [plain(x) for x in v]
    # pandas is not imported for this: if it isn't loaded, no value can be a pandas one (the endpoints that read only Neon never load it)
    pd = sys.modules.get("pandas")
    if v is None or (pd is not None and v is pd.NaT):
        return None
    if pd is not None and isinstance(v, pd.Timestamp):
        return v.date().isoformat() if v == v.normalize() and v.tzinfo is None else v.isoformat()
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if hasattr(v, "item") and not isinstance(v, str | bytes):
        v = v.item()
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def records(df: pd.DataFrame) -> list[dict]:
    if df is None or df.empty:
        return []
    return [plain(r) for r in df.to_dict("records")]


def need_store(p):
    store = p.open_store()
    if store is None:
        raise Unavailable("The data directory does not exist yet (no CURRENT under QUANTLAB_DATA)")
    return store


def run_dir(p, run_id: str) -> Path:
    """A run directory (when logs, charts and the daily insights are needed). Source of truth exists, not local: the whole directory is downloaded from the source of truth first."""
    _check(run_id)
    from quantlab.data.mirror import local_dir
    return local_dir(p.runs_root.parent, f"{p.runs_root.name}/{run_id}")


def run_file(p, run_id: str, name: str) -> Path:
    """One file in a run directory (the list page only needs run.json). Source of truth exists, not local: download only this one."""
    _check(run_id)
    from quantlab.data.mirror import local_file
    return local_file(p.runs_root.parent, f"{p.runs_root.name}/{run_id}/{name}")


def _check(run_id: str) -> None:
    if not RUN_ID.match(run_id):
        raise HTTPException(400, "Malformed run_id")


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except ValueError:
        raise HTTPException(500, f"{path.name} is not valid JSON") from None


def run_files(p, run_id: str) -> dict:
    """The run.json and evaluation.json of a run directory (None if missing)."""
    return {"run": read_json(run_file(p, run_id, "run.json")), "evaluation": read_json(run_file(p, run_id, "evaluation.json"))}


def to_date(text: str | None, name: str) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise HTTPException(400, f"{name} must be YYYY-MM-DD") from None
