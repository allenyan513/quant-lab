"""Your own data: `data/mine/` (2026-11-26).

Everything else under `data/` is downloaded from online and managed by the program (sync, version switch, cleanup), and
is read-only. **`data/mine/` is your own territory**:
things pulled from new data sources (news, social media, other APIs), tables you made, features you computed. The program
never touches it: no sync, no cleanup,
and it is not in git (`data/` as a whole is not in git).

One table = one file `data/mine/<name>.parquet`, with the name in lowercase letters, digits and underscores. Column
conventions:

    date        which day this row is about (required)
    known_date  the day this row became known (optional). Without this column the row counts as known after the
                close of date, like prices.
                For example a news item published after the close on Monday has date Monday; statements whose period
                ends at the end of March and are published on April 20 have date March 31 and
                known_date April 20. **When reading, only rows already known at the time are given**, so with known_date
                right, a backtest does not peek into the future.
    sid         which security (needed for per-security data). If you only have codes: convert them to sids with
                DataPortal's sids(["AAPL", ...]).
    other columns are free.

    save(name, df, root)      write a table (overwrites the whole thing), checked against the conventions above first
    names(root)               which tables exist: [{name, rows, first, last, columns}]
    path(name, root)          where the file is

Reading: in research `DataPortal.mine(name)`, in a strategy `self.mine(name)`; both return only rows already known at
the time.
root is the data directory (QUANTLAB_DATA in the config, by default data/ in the repo).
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
    """Check against the conventions and tidy: date and known_date become dates, sid becomes an integer. Raises an error
    saying what is wrong."""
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
    """Write one of your own tables (overwrites the whole thing). Returns the file path."""
    p = path(name, root)
    out = check(df)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".parquet.tmp")
    out.to_parquet(tmp, index=False)
    tmp.replace(p)
    return p


def names(root: str | Path) -> list[dict]:
    """Which tables are in data/mine/."""
    d = folder(root)
    out = []
    for p in sorted(d.glob("*.parquet")) if d.is_dir() else []:
        df = pd.read_parquet(p)
        dates = pd.to_datetime(df["date"]) if "date" in df.columns else pd.Series(dtype="datetime64[ns]")
        out.append({"name": p.stem, "rows": len(df), "first": dates.min() if len(dates) else None,
                    "last": dates.max() if len(dates) else None, "columns": list(df.columns)})
    return out
