"""自己的数据：`data/mine/`（2026-11-26）。

`data/` 下的其他东西是从线上下载的，由程序管（同步、换版本、清理），只读。**`data/mine/` 是你自己的地盘**：
新数据源（新闻、社交媒体、别的 API）拉下来的东西、自己做的表、自己算的因子。程序永远不碰它：不同步、不清理，
也不进 git（`data/` 整个不进 git）。

一张表 = 一个文件 `data/mine/<名字>.parquet`，名字用小写字母、数字、下划线。列的约定：

    date        这一行说的是哪一天（必须有）
    known_date  这一行哪一天才知道（可选）。没有这一列就当 date 当天收盘以后才知道，和价格一样。
                比如一条新闻是周一盘后发的，date 写周一；财报 3 月底的期末、4 月 20 日才公布，date 写 3 月 31 日、
                known_date 写 4 月 20 日。**读的时候只给当时已经知道的行**，所以 known_date 写对了，回测就不会偷看未来。
    sid         哪只证券（按证券的数据要有）。只有代码的：DataPortal 的 sids(["AAPL", …]) 换成 sid。
    其余的列随便。

    save(name, df, root)      写一张表（整个覆盖），先按上面的约定检查
    names(root)               有哪些表：[{name, rows, first, last, columns}]
    path(name, root)          文件在哪

读：研究里 `DataPortal.mine(name)`，策略里 `self.mine(name)`；都只返回当时已经知道的行。
root 是数据目录（配置里的 QUANTLAB_DATA，默认仓库里的 data/）。
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from quantlab.contracts.errors import QuantLabError

DIR = "mine"
NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


def folder(root: str | Path) -> Path:
    return Path(root) / DIR


def path(name: str, root: str | Path) -> Path:
    if not NAME.match(name or ""):
        raise QuantLabError(f"Table name {name!r} is not allowed: start with a lowercase letter and use only lowercase letters, digits and underscores (e.g. news_sentiment)")
    return folder(root) / f"{name}.parquet"


def check(df: pd.DataFrame) -> pd.DataFrame:
    """按约定检查并整理：date、known_date 变成日期，sid 变成整数。不对就报错，说清楚哪里不对。"""
    if not isinstance(df, pd.DataFrame):
        raise QuantLabError(f"Expected a DataFrame, got {type(df).__name__}")
    df = df.reset_index(drop=not any(n in ("date", "sid") for n in (df.index.names or [])))
    if "date" not in df.columns:
        raise QuantLabError(f"Missing the date column (which day each row is about). Columns now: {list(df.columns)}")
    out = df.copy()
    for col in ("date", "known_date"):
        if col in out.columns:
            try:
                out[col] = pd.to_datetime(out[col]).dt.tz_localize(None).dt.normalize()
            except (ValueError, TypeError) as e:
                raise QuantLabError(f"Column {col} has values that are not dates: {e}") from None
            if out[col].isna().any():
                raise QuantLabError(f"Column {col} has {int(out[col].isna().sum())} empty values: every row needs one")
    if "sid" in out.columns:
        if out["sid"].isna().any():
            raise QuantLabError(f"Column sid has {int(out['sid'].isna().sum())} empty values: drop rows that have no sid first")
        out["sid"] = out["sid"].astype("int64")
    return out


def save(name: str, df: pd.DataFrame, root: str | Path) -> Path:
    """写一张自己的表（整个覆盖）。返回文件路径。"""
    p = path(name, root)
    out = check(df)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".parquet.tmp")
    out.to_parquet(tmp, index=False)
    tmp.replace(p)
    return p


def names(root: str | Path) -> list[dict]:
    """data/mine/ 里有哪些表。"""
    d = folder(root)
    out = []
    for p in sorted(d.glob("*.parquet")) if d.is_dir() else []:
        df = pd.read_parquet(p)
        dates = pd.to_datetime(df["date"]) if "date" in df.columns else pd.Series(dtype="datetime64[ns]")
        out.append({"name": p.stem, "rows": len(df), "first": dates.min() if len(dates) else None,
                    "last": dates.max() if len(dates) else None, "columns": list(df.columns)})
    return out
