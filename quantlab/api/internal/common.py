"""各个接口模块共用的小工具：把 DataFrame 和数据库的行变成 JSON 能放的样子、读运行目录、分页参数。"""
import json
import math
import re
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import psycopg
from fastapi import HTTPException

from .providers import Unavailable


def save_if_allowed(connect, save) -> bool:
    """把接口里现算的结果存回库（下次直接读）。连的是队员账号（qclab_member，这些表只能读）存不进去就算了，
    这次照样返回现算的结果，下次再算。返回存没存进去。"""
    try:
        with connect() as conn:
            save(conn)
        return True
    except psycopg.errors.InsufficientPrivilege:
        return False


RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")
GRADES = ("S", "A", "B", "C", "D")


def plain(v):
    """一个值 → JSON 能放的：Timestamp 变日期或时刻的写法，NaN 变 None，numpy 的数变 Python 的数。"""
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [plain(x) for x in v]
    if v is None or v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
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
    """一个运行目录（日志、图、每天的评级都要用时）。有正本、本地没有：整个目录先从正本下载。"""
    _check(run_id)
    from quantlab.data.mirror import local_dir
    return local_dir(p.runs_root.parent, f"{p.runs_root.name}/{run_id}")


def run_file(p, run_id: str, name: str) -> Path:
    """运行目录里的一个文件（列表页只要 run.json）。有正本、本地没有：只下载这一个。"""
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
    """一个运行目录的 run.json 和 evaluation.json（没有就是 None）。"""
    return {"run": read_json(run_file(p, run_id, "run.json")), "evaluation": read_json(run_file(p, run_id, "evaluation.json"))}


def to_date(text: str | None, name: str) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise HTTPException(400, f"{name} must be YYYY-MM-DD") from None
