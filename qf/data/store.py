"""DataStore: qf's datasets as Parquet files in one directory, plus DuckDB
for ad-hoc questions.

    store = DataStore()                  # data/qf/ (or QF_DATA_DIR)
    store.write("earnings", df)          # checks the key and the known column
    df = store.read("earnings", columns=["sid", "sue", "known"])
    store.sql("select count(*) from earnings where known >= '2026-01-01'")
    store.version()                      # changes whenever any dataset changes

A run records store.version(), so a result says which data it was made on.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd

from qf import paths
from qf.data import schema


class DataStore:
    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else paths.STORE

    def path(self, name: str) -> Path:
        schema.get(name)
        return self.root / f"{name}.parquet"

    def exists(self, name: str) -> bool:
        return self.path(name).exists()

    def names(self) -> list[str]:
        return [n for n in schema.DATASETS if self.exists(n)]

    def write(self, name: str, df: pd.DataFrame, note: str = "") -> None:
        spec = schema.get(name)
        missing = [c for c in spec.key + ((spec.known,) if spec.known else ()) if c not in df.columns]
        if missing:
            raise ValueError(f"{name}: missing columns {missing}")
        dup = df.duplicated(list(spec.key)).sum()
        if dup:
            raise ValueError(f"{name}: {dup:,} duplicate keys {spec.key}")
        if spec.known and df[spec.known].isna().any():
            raise ValueError(f"{name}: {df[spec.known].isna().sum():,} rows without a known session")
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path(name).with_suffix(".tmp")
        df.reset_index(drop=True).to_parquet(tmp, index=False)
        tmp.replace(self.path(name))
        self._manifest(name, len(df), note)

    def read(self, name: str, columns: list[str] | None = None) -> pd.DataFrame:
        if not self.exists(name):
            raise FileNotFoundError(f"dataset {name!r} not in {self.root} - run: python -m qf.data.importers.quant_stock_selection")
        return pd.read_parquet(self.path(name), columns=columns)

    def sql(self, query: str) -> pd.DataFrame:
        """DuckDB over every stored dataset, each available as a view by name."""
        con = duckdb.connect()
        for n in self.names():
            con.execute(f"create view {n} as select * from read_parquet('{self.path(n)}')")
        return con.execute(query).df()

    def version(self) -> str:
        """A short hash of every dataset's size and modification time."""
        h = hashlib.sha1()
        for n in sorted(self.names()):
            st = self.path(n).stat()
            h.update(f"{n}:{st.st_size}:{st.st_mtime_ns};".encode())
        return h.hexdigest()[:12]

    def manifest(self) -> dict:
        f = self.root / "manifest.json"
        return json.loads(f.read_text()) if f.exists() else {}

    def _manifest(self, name: str, rows: int, note: str) -> None:
        m = self.manifest()
        m[name] = {"rows": rows, "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "note": note}
        (self.root / "manifest.json").write_text(json.dumps(m, indent=2, sort_keys=True))
