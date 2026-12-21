"""Storage kernel: versions, reads and writes of the data directory.

Layout of the data directory:

    <root>/CURRENT                         one line of text: the name of the manifest in effect
    <root>/manifests/<version>.json       the manifest of one version: which files make up each table
    <root>/core/<table>/<partition>/<hash>.parquet  data files. Never changed once written;
                                           the file name is a hash of the content
    <root>/features/<table>/<partition>/<hash>.parquet
    <root>/raw/fmp/<endpoint>/<time>.jsonl.gz   FMP's raw responses
    <root>/runs/, <root>/objects/          run outputs (not managed by the manifest)

Rules:
- One version = one manifest. Once a Store object is open it always sees the same version.
- Update = write new files -> write a new manifest -> finally point CURRENT at the new manifest. If any earlier step
  fails, CURRENT has not moved.
- Only one writer at a time. Store does not guarantee this itself; the caller takes the pipeline lock
  (quantlab/data/lock.py).
- No point-in-time filtering here. Upper-layer code reads data through quantlab.data.portal.DataPortal, not Store.read
  directly.

A data directory with a master copy (it has a MIRROR file holding the master's address, placed by
quantlab/data/mirror.py):
- The local directory is a cache of the master: when a read needs a data file that is not local, it is downloaded from
  the master first (per table, per partition, only when used).
- Read-only by default. Writing needs the pipeline's lock: mirror.writing(), or the daily pipeline itself
  (writable=True).
- On commit the master is pushed first: new data files -> new manifest -> swap the master's CURRENT (only if it is still
  this commit's parent version) -> finally swap the local CURRENT.
  If the master swap fails (someone else committed first): StoreConflict, and the local CURRENT does not move either.
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import io
import json
import os
import re
import threading
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from quantlab.core.errors import SchemaError, StoreConflict, StoreReadOnly
from quantlab.data.schemas import TABLES, D, TableSpec, normalize
from quantlab.data.schemas import TS as TIMESTAMP

from . import sync

if TYPE_CHECKING:
    import pandas as pd

# duckdb, pandas and pyarrow are imported inside the methods that read or write data: manifest(), info(), versions() and tables() are plain
# JSON, and the console API uses only those (2026-11-27, issue #268; tests/web/test_modules.py)

_DUCK_TYPES = {"float64": "DOUBLE", "string": "VARCHAR", "date32": "DATE", "bool": "BOOLEAN", "int32": "INTEGER",
               "timestamp[s]": "TIMESTAMP_S"}
ALL = "all"            # the only partition name of a table that is not partitioned


MARK = "MIRROR"        # this file in the data directory = the address of the master (placed by mirror.ensure_fresh)
# True while mirror.writing() holds the lock: only then can a data directory with a master be written
_write_ok = False


class Store:
    def __init__(self, root: str | Path, version: str | None = None, writable: bool = False):
        """Open one version of the data directory. version=None reads the one CURRENT points to.
        writable: a data directory with a master can also be written (used by the daily pipeline, which holds the lock
        itself)."""
        self.root = Path(root)
        mark = self.root / MARK
        self.origin = mark.read_text().strip() if mark.exists() else None
        self.writable = writable
        if version is None:
            current = self.root / "CURRENT"
            if not current.exists():
                raise FileNotFoundError(f"{self.root} is not a data directory (no CURRENT). Create one with Store.init()")
            version = current.read_text().strip()
        path = self.root / "manifests" / f"{version}.json"
        if not path.exists():
            raise FileNotFoundError(f"Data directory {self.root} has no version {version}")
        self.version = version
        self.manifest = json.loads(path.read_text())
        self._duck, self._views, self._remote = None, set(), None
        self._lock = threading.Lock()
        self._remote_lock = threading.Lock()        # its own: _origin can be reached while _lock is held (building a view)

    @classmethod
    def _staged(cls, parent: Store, manifest: dict) -> Store:
        """A version that exists only in memory: "what it would look like if the transaction were committed", before the
        commit."""
        self = cls.__new__(cls)
        self.root, self.version, self.manifest = parent.root, "(uncommitted)", manifest
        self.origin, self.writable, self._remote = parent.origin, False, parent._remote
        self._duck, self._views, self._lock = None, set(), threading.Lock()
        self._remote_lock = threading.Lock()
        return self

    # -- Read --

    def tables(self) -> list[str]:
        return sorted(self.manifest["tables"])

    def has(self, table: str) -> bool:
        return table in self.manifest["tables"]

    def info(self, table: str) -> dict:
        """{"rows", "min_date", "max_date", "files"}. Rows is 0 when the table does not exist. Dates are ISO strings or
        None."""
        t = self.manifest["tables"].get(table)
        if t is None:
            return {"rows": 0, "min_date": None, "max_date": None, "files": 0}
        return {"rows": t["rows"], "min_date": t.get("min_date"), "max_date": t.get("max_date"),
                "files": len(t["partitions"])}

    def provenance(self) -> dict:
        """Which data a run read, for its run.json: this version, when it was made, and the sources of its tables
        (TableSpec.source; tables QuantLab builds from other tables add none)."""
        sources = {TABLES[t].source for t in self.manifest["tables"] if t in TABLES} - {None}
        return {"version": self.version, "created_at": self.manifest.get("created_at"), "sources": sorted(sources)}

    def partitions(self, table: str) -> list[str]:
        """Partition names of this table, sorted (years for tables partitioned by year). Empty if the table does not
        exist."""
        return sorted(self.manifest["tables"].get(table, {}).get("partitions", {}))

    def read(self, table: str, columns: Sequence[str] | None = None, where: str | None = None,
             params: Sequence | None = None, partitions: Sequence[str] | None = None) -> pd.DataFrame:
        """Read a table. where is a SQL condition (DuckDB syntax), params fill its placeholders. No point-in-time
        filtering.
        partitions: read only these partitions (e.g. only this year's features table; with a master, only these files are
        downloaded)."""
        if table not in TABLES and table not in self.manifest["tables"]:
            raise KeyError(f"No such table: {table}")
        cols = ", ".join(f'"{c}"' for c in columns) if columns else "*"
        tail = f" where {where}" if where else ""
        if partitions is None:
            return self.sql(f'select {cols} from "{table}"' + tail, params)
        parts = self.manifest["tables"].get(table, {}).get("partitions", {})
        entries = [parts[p] for p in partitions if p in parts]
        if not entries:                                     # not the whole table's view: that would download every file
            return _empty(table, columns)
        files = ", ".join(_quote(str(self._local(e))) for e in entries)
        return self._query(f"select {cols} from read_parquet([{files}], union_by_name = true)" + tail, params)

    def sql(self, query: str, params: Sequence | None = None) -> pd.DataFrame:
        """Arbitrary SQL. Each table is a view of the same name; tables in the contract but not yet in the data
        directory are empty views.
        A view is built only when a query first mentions the table (with a master, its files are downloaded then)."""
        for name in self.manifest["tables"]:
            if name not in self._views and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", query):
                self._view(name)
        return self._query(query, params)

    def _query(self, query: str, params: Sequence | None) -> pd.DataFrame:
        cur = self._conn().cursor()
        try:
            return normalize(cur.execute(query, list(params or [])).df())
        finally:
            cur.close()

    def _conn(self):
        """An in-memory DuckDB. Tables without data become empty views first; tables with data are built in _view."""
        with self._lock:
            if self._duck is None:
                import duckdb  # lazy: loads duckdb
                duck = duckdb.connect(":memory:")
                for name, spec in TABLES.items():
                    if name not in self.manifest["tables"]:
                        cols = ", ".join(f'cast(null as {_DUCK_TYPES[k]}) as "{c}"' for c, k in spec.columns.items())
                        duck.execute(f'create view "{name}" as select * from (select {cols}) where false')
                self._duck = duck
        return self._duck

    def close(self) -> None:
        """Let go of the DuckDB connection and the memory it holds (it keeps what queries read: a gigabyte after a day's
        work). The store stays usable: the next query opens a new connection. For a process that reads now and then
        (a paper node between two days)."""
        with self._lock:
            duck, self._duck, self._views = self._duck, None, set()
        if duck is not None:
            duck.close()

    def _view(self, name: str) -> None:
        """Build a view for a table that has data. The view records only file names; files are read at query time, and
        only the columns used."""
        files = ", ".join(_quote(str(self._local(p))) for p in self.manifest["tables"][name]["partitions"].values())
        duck = self._conn()
        with self._lock:
            if name not in self._views:
                duck.execute(f'create or replace view "{name}" as select * from read_parquet([{files}], union_by_name = true)')
                self._views.add(name)

    def _local(self, entry: dict) -> Path:
        """Local path of a file in the manifest. If it is not local and there is a master: download it first."""
        path = self.root / entry["path"]
        if not path.exists() and self.origin:
            sync.fetch(self._origin(), self.root, entry)
        return path

    def _origin(self):
        with self._remote_lock:                     # concurrent first requests share one client (#277)
            if self._remote is None:
                self._remote = sync.remote_of(self.origin)
        return self._remote

    # -- Write --

    def begin(self, note: str = "") -> Txn:
        if self.origin and not (self.writable or _write_ok):
            raise StoreReadOnly(f"{self.root} is a copy of {self.origin} and is normally read-only. Writing the source of truth needs "
                                "the pipeline lock: use quantlab.data.mirror.writing() (as ql admin features push does)")
        return Txn(self, note)

    # -- Versions --

    @staticmethod
    def init(root: str | Path) -> Store:
        """Create an empty data directory (no tables in the first manifest). If it is already a data directory, just
        open it."""
        root = Path(root)
        if (root / "CURRENT").exists():
            return Store(root)
        manifest = _seal({"tables": {}, "raw": [], "parent": None, "note": "init"})
        _put(root / "manifests" / f"{manifest['version']}.json", _dump(manifest))
        _put(root / "CURRENT", manifest["version"].encode(), overwrite=True)
        return Store(root)

    @staticmethod
    def versions(root: str | Path) -> list[dict]:
        """All manifests, newest first: [{"version", "created_at", "note", "parent", "current"}]."""
        root = Path(root)
        current = (root / "CURRENT").read_text().strip()
        out = []
        for p in (root / "manifests").glob("*.json"):
            m = json.loads(p.read_text())
            out.append({"version": m["version"], "created_at": m["created_at"], "note": m.get("note", ""),
                        "parent": m.get("parent"), "current": m["version"] == current})
        return sorted(out, key=lambda v: (v["created_at"], v["version"]), reverse=True)

    @staticmethod
    def rollback(root: str | Path, version: str) -> None:
        """Point the local data directory's CURRENT back at an old version. The files are all still there, so only the
        pointer changes.
        A data directory with a master is not rolled back here: use mirror.rollback (which changes the master)."""
        root = Path(root)
        if (root / MARK).exists():
            raise StoreReadOnly(f"{root} is a copy of the source of truth: a rollback changes the source of truth, use ql admin job rollback")
        if not (root / "manifests" / f"{version}.json").exists():
            raise FileNotFoundError(f"Data directory {root} has no version {version}")
        _put(root / "CURRENT", version.encode(), overwrite=True)


class Txn:
    """One update. write / append write files out and record them; commit makes them take effect."""

    def __init__(self, store: Store, note: str = ""):
        self.store, self.note = store, note
        # (table, partition) -> manifest entry; None = delete this partition
        self._changes: dict[tuple[str, str], dict | None] = {}
        self._raw: list[str] = []
        self._closed = False

    def write(self, table: str, df: pd.DataFrame, partition: str | None = None, replace_table: bool = False) -> None:
        """Replace a table's partitions as a whole.
        For tables partitioned by year: with partition=None, split by year and replace each year present in df, leaving
        other years alone;
        with partition (a year) given, df must lie entirely in that year. Unpartitioned table: replace the whole table.
        replace_table=True: after commit this table is exactly df, and partitions not in df are deleted.
        Validated against TableSpec before writing: all columns present, types right, primary key unique, known_date not
        null."""
        self._open()
        spec = _spec(table)
        written = set()
        if spec.by_year:
            import pandas as pd  # lazy: loads pandas
            years = pd.to_datetime(df[spec.date_col]).dt.year
            if years.isna().any():
                raise SchemaError(f"{table}: partition date column {spec.date_col} has empty values")
            if partition is not None and (years.astype(int).astype(str) != str(partition)).any():
                raise SchemaError(f"{table}: partition {partition} was given, but the data has other years")
            for year, part in df.groupby(years.astype(int)):
                self._write_one(spec, part, str(year))
                written.add(str(year))
        else:
            self._write_one(spec, df, ALL)
            written.add(ALL)
        if replace_table:
            for name in self._partitions(table):
                if name not in written:
                    self._changes[(table, name)] = None

    def append(self, table: str, df: pd.DataFrame) -> None:
        """Merge into existing data by primary key (new rows overwrite old). Reads and rewrites only the partitions df
        touches. The daily increment uses this."""
        self._open()
        spec = _spec(table)
        df = _dates(spec, df)
        if spec.by_year:
            years = df[spec.date_col].dt.year
            if years.isna().any():
                raise SchemaError(f"{table}: partition date column {spec.date_col} has empty values")
            groups = [(str(int(y)), part) for y, part in df.groupby(years)]
        else:
            groups = [(ALL, df)]
        import pandas as pd  # lazy: loads pandas
        for partition, new in groups:
            old = self._read_partition(spec, partition)
            merged = new if old.empty else pd.concat([old, new], ignore_index=True)
            merged = merged.drop_duplicates(list(spec.key), keep="last")
            self._write_one(spec, merged, partition)

    def drop(self, table: str) -> None:
        """Remove a table from the new version (older versions keep it). For a table no longer registered, such as
        quarantine (2026-12-14)."""
        self._open()
        for name in self._partitions(table):
            self._changes[(table, name)] = None

    def raw(self, endpoint: str, lines: Iterable, source: str = "fmp") -> None:
        """Archive a batch of raw responses: raw/<source>/<endpoint>/<time>.jsonl.gz, one JSON per line. Belongs to no
        table, only the file name is recorded in the manifest.
        source: where the data came from, default fmp; the Ken French library is french."""
        self._open()
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        n = len(self._raw)
        # the next free number: two commits in the same second gave the same name, and _put kept only the first (#369)
        while (self.store.root / (rel := f"raw/{source}/{endpoint.strip('/')}/{stamp}-{n:04d}.jsonl.gz")).exists():
            n += 1
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
            for line in lines:
                gz.write(json.dumps(line, ensure_ascii=False, default=str).encode() + b"\n")
        _put(self.store.root / rel, buf.getvalue())
        self._raw.append(rel)

    def preview(self) -> Store:
        """What the data would look like if committed now: a read-only Store. Pre-commit checks use it."""
        return Store._staged(self.store, self._manifest())

    def commit(self) -> str:
        """Write the new manifest, switch CURRENT, return the new version name. If nothing changed no new version is
        made and the old version name is returned.
        If CURRENT was changed by someone else after opening: raise StoreConflict, CURRENT does not move."""
        self._open()
        if not self._changes and not self._raw:
            self._closed = True
            return self.store.version
        manifest = _seal(self._manifest())
        root = self.store.root
        _put(root / "manifests" / f"{manifest['version']}.json", _dump(manifest))
        if self.store.origin:
            # master first: if it fails we stop here, and the local CURRENT does not move either
            self._push(manifest)
        _swap(root / "CURRENT", manifest["version"].encode(), expect=self.store.version)     # this step is the switch
        self._closed = True
        return manifest["version"]

    def _push(self, manifest: dict) -> None:
        """Push what was written this time to the master: data files, raw responses, manifest, finally swap the master's
        CURRENT. All are new file names, never changed once written."""
        remote, root = self.store._origin(), self.store.root
        files = [e["path"] for e in self._changes.values() if e is not None] + list(self._raw)
        files.append(f"manifests/{manifest['version']}.json")
        for rel in dict.fromkeys(files):
            remote.write(rel, (root / rel).read_bytes(), overwrite=False)
        remote.swap("CURRENT", manifest["version"].encode(), expect=self.store.version)

    def abort(self) -> None:
        """Abandon this update. Data files already written are referenced by no manifest and left for the cleanup job;
        archived raw responses are deleted."""
        for rel in self._raw:
            (self.store.root / rel).unlink(missing_ok=True)
        self._changes, self._raw, self._closed = {}, [], True

    # -- Internal --

    def _open(self):
        if self._closed:
            raise RuntimeError("This transaction was already committed or aborted")

    def _partitions(self, table: str) -> dict[str, dict]:
        """Partitions of this table now: those in the manifest, overlaid with what this transaction changed."""
        parts = dict(self.store.manifest["tables"].get(table, {}).get("partitions", {}))
        for (t, name), entry in self._changes.items():
            if t == table:
                if entry is None:
                    parts.pop(name, None)
                else:
                    parts[name] = entry
        return parts

    def _read_partition(self, spec: TableSpec, partition: str) -> pd.DataFrame:
        entry = self._partitions(spec.name).get(partition)
        if entry is None:
            return spec.empty()
        path = _quote(str(self.store._local(entry)))
        import duckdb  # lazy: loads duckdb
        return normalize(duckdb.sql(f"select * from read_parquet([{path}])").df())

    def _write_one(self, spec: TableSpec, df: pd.DataFrame, partition: str) -> None:
        import pyarrow.compute as pc  # lazy: loads pyarrow
        import pyarrow.parquet as pq  # lazy: loads pyarrow
        # validate; sorting gives the same content the same file
        table = spec.arrow(df).sort_by([(k, "ascending") for k in spec.key])
        buf = io.BytesIO()
        pq.write_table(table, buf, compression="zstd")
        data = buf.getvalue()
        digest = hashlib.sha256(data).hexdigest()
        rel = f"{spec.layer}/{spec.name}/{partition}/{digest[:32]}.parquet"
        # skip if the file already exists: same content
        _put(self.store.root / rel, data)
        entry = {"path": rel, "rows": table.num_rows, "sha256": digest}
        if spec.date_col and table.num_rows:
            lo_hi = pc.min_max(table[spec.date_col]).as_py()
            if lo_hi["min"] is not None:
                entry["min_date"], entry["max_date"] = lo_hi["min"].isoformat(), lo_hi["max"].isoformat()
        self._changes[(spec.name, partition)] = entry

    def _manifest(self) -> dict:
        m = copy.deepcopy(self.store.manifest)
        touched = {t for t, _ in self._changes}
        for table in touched:
            parts = self._partitions(table)
            if not parts:
                m["tables"].pop(table, None)
                continue
            lows = [p["min_date"] for p in parts.values() if p.get("min_date")]
            highs = [p["max_date"] for p in parts.values() if p.get("max_date")]
            m["tables"][table] = {"partitions": dict(sorted(parts.items())), "rows": sum(p["rows"] for p in parts.values()),
                                  "min_date": min(lows) if lows else None, "max_date": max(highs) if highs else None}
        m["raw"] = list(self._raw)
        m["parent"], m["note"] = self.store.version if self.store.version != "(uncommitted)" else None, self.note
        return m


def _spec(table: str) -> TableSpec:
    if table not in TABLES:
        raise SchemaError(f"Unregistered table: {table} (table schemas are in quantlab/data/schemas.py)")
    return TABLES[table]


def _dates(spec: TableSpec, df: pd.DataFrame) -> pd.DataFrame:
    """Make date and time columns uniformly datetime64[ns] so that old and new data line up when merged by primary key.
    Returns a copy."""
    import pandas as pd  # lazy: loads pandas
    df = df.copy()
    for col, kind in spec.columns.items():
        if kind in (D, TIMESTAMP) and col in df.columns:
            df[col] = pd.to_datetime(df[col]).astype("datetime64[ns]")
    return df


def _seal(manifest: dict) -> dict:
    """Stamp the manifest with a time and a name. Name = time + content hash, so names never collide."""
    now = datetime.now(UTC)
    manifest = {k: v for k, v in manifest.items() if k != "version"}
    manifest["created_at"] = now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    manifest["version"] = f"{now:%Y-%m-%dT%H%MZ}-{digest[:6]}"
    return manifest


def _dump(manifest: dict) -> bytes:
    return json.dumps(manifest, ensure_ascii=False, indent=1).encode()


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _empty(table: str, columns: Sequence[str] | None) -> pd.DataFrame:
    """An empty result for table, without reading any file: the schema's columns and types. A requested column the
    schema does not list (a feature column of the features table) comes back as float64, the type of every feature."""
    import pandas as pd  # lazy: loads pandas
    df = TABLES[table].empty() if table in TABLES else pd.DataFrame()
    if columns is None:
        return df
    for c in columns:
        if c not in df.columns:
            df[c] = pd.Series(dtype="float64")
    return df[list(columns)]


def _swap(path: Path, data: bytes, expect: str) -> None:
    """Switch CURRENT: write only if its current content is still expect (the version at open time), otherwise raise
    StoreConflict and change nothing.
    Already at the new version is success, not a conflict: with a master, the master's CURRENT is swapped first, and
    mirror.ensure_fresh (console requests, no lock) can copy it down before this local swap runs."""
    current = path.read_text().strip()
    if current == data.decode():
        return
    if current != expect:
        raise StoreConflict(f"Opened at version {expect}, but CURRENT is now {current}")
    _put(path, data, overwrite=True)


def _put(path: Path, data: bytes, overwrite: bool = False) -> None:
    """Write a file: write a temp file then rename, so others see either the old or the complete new one."""
    if path.exists() and not overwrite:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}-{threading.get_ident()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def updated_through(store: Store) -> date | None:
    """The trading day the data is updated to: the last day of the calendar table. None if the store is empty.
    Here rather than in update.py (which re-exports it) so the console's home page reads it without importing the whole update module."""
    last = store.info("calendar")["max_date"]
    return date.fromisoformat(last) if last else None
