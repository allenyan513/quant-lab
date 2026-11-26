"""存储内核：数据目录的版本、读、写。

数据目录的布局：

    <root>/CURRENT                         一行文字：当前生效的清单的名字
    <root>/manifests/<版本>.json           一个版本的清单：每张表由哪些文件组成
    <root>/core/<表>/<分区>/<哈希>.parquet  数据文件。写出去就不再改，文件名是内容的哈希
    <root>/features/<表>/<分区>/<哈希>.parquet
    <root>/raw/fmp/<接口>/<时刻>.jsonl.gz   FMP 的原始响应
    <root>/runs/、<root>/objects/          运行产物（不归清单管）

规则：
- 一个版本 = 一份清单。Store 对象打开之后永远看到同一个版本。
- 更新 = 写新文件 -> 写新清单 -> 最后把 CURRENT 指向新清单。前面任何一步失败，CURRENT 没动。
- 同一时刻只能有一个写的人。这一条 Store 自己不保证，由调用方在数据库里加锁（core.db.advisory_lock）。
- 这里不做时点过滤。上层代码读数据走 quantlab.data.portal.DataPortal，不直接用 Store.read。

有正本的数据目录（目录里有 MIRROR 文件，内容是正本的地址，quantlab/data/mirror.py 放的）：
- 本地目录是正本的缓存：读到本地没有的数据文件，先从正本下载（按表、按分区，用到才下）。
- 默认只读。写要拿着流水线的锁：mirror.writing()，或者每日流水线自己（writable=True）。
- 提交时先推正本：新的数据文件 -> 新清单 -> 换正本的 CURRENT（它还是这次的父版本才换）-> 最后换本地的 CURRENT。
  正本没换成（别人先提交了）：StoreConflict，本地的 CURRENT 也不动。
"""
import copy
import gzip
import hashlib
import io
import json
import os
import re
import threading
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq

from quantlab.contracts.errors import SchemaError, StoreConflict
from quantlab.contracts.schemas import TABLES, D, TableSpec, normalize
from quantlab.contracts.schemas import TS as TIMESTAMP

_DUCK_TYPES = {"float64": "DOUBLE", "string": "VARCHAR", "date32": "DATE", "bool": "BOOLEAN", "int32": "INTEGER",
               "timestamp[s]": "TIMESTAMP_S"}
ALL = "all"            # 不分区的表唯一的分区名


MARK = "MIRROR"        # 数据目录里的这个文件 = 正本的地址（mirror.ensure_fresh 放的）
_write_ok = False      # mirror.writing() 拿着锁的时候为 True：有正本的数据目录这时才能写


class Store:
    def __init__(self, root: str | Path, version: str | None = None, writable: bool = False):
        """打开数据目录的一个版本。version=None 读 CURRENT 指向的那个。
        writable：有正本的数据目录也能写（每日流水线用，它自己拿着锁）。"""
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

    @classmethod
    def _staged(cls, parent: "Store", manifest: dict) -> "Store":
        """一个只在内存里的版本：事务提交之前"假如提交了会是什么样"。"""
        self = cls.__new__(cls)
        self.root, self.version, self.manifest = parent.root, "(uncommitted)", manifest
        self.origin, self.writable, self._remote = parent.origin, False, parent._remote
        self._duck, self._views, self._lock = None, set(), threading.Lock()
        return self

    # —— 读 ——

    def tables(self) -> list[str]:
        return sorted(self.manifest["tables"])

    def has(self, table: str) -> bool:
        return table in self.manifest["tables"]

    def info(self, table: str) -> dict:
        """{"rows", "min_date", "max_date", "files"}。表不存在时行数是 0。日期是 ISO 字符串或 None。"""
        t = self.manifest["tables"].get(table)
        if t is None:
            return {"rows": 0, "min_date": None, "max_date": None, "files": 0}
        return {"rows": t["rows"], "min_date": t.get("min_date"), "max_date": t.get("max_date"),
                "files": len(t["partitions"])}

    def partitions(self, table: str) -> list[str]:
        """这张表的分区名，排好序（按年分区的表是年份）。表不存在时是空的。"""
        return sorted(self.manifest["tables"].get(table, {}).get("partitions", {}))

    def read(self, table: str, columns: Sequence[str] | None = None, where: str | None = None,
             params: Sequence | None = None, partitions: Sequence[str] | None = None) -> pd.DataFrame:
        """读一张表。where 是 SQL 条件（DuckDB 语法），params 填它的占位符。不做时点过滤。
        partitions：只读这几个分区（比如只读今年的因子表；有正本时也只下载这几个文件）。"""
        if table not in TABLES and table not in self.manifest["tables"]:
            raise KeyError(f"No such table: {table}")
        cols = ", ".join(f'"{c}"' for c in columns) if columns else "*"
        tail = f" where {where}" if where else ""
        if partitions is None:
            return self.sql(f'select {cols} from "{table}"' + tail, params)
        parts = self.manifest["tables"].get(table, {}).get("partitions", {})
        entries = [parts[p] for p in partitions if p in parts]
        if not entries:
            return self.sql(f'select {cols} from "{table}" where false')
        files = ", ".join(_quote(str(self._local(e))) for e in entries)
        return self._query(f"select {cols} from read_parquet([{files}], union_by_name = true)" + tail, params)

    def sql(self, query: str, params: Sequence | None = None) -> pd.DataFrame:
        """任意 SQL。每张表是一个同名的视图；契约里有、数据目录里还没有的表是空的视图。
        视图在查询第一次提到这张表时才建（有正本时这时才下载它的文件）。"""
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
        """一个内存里的 DuckDB。还没有数据的表先建成空的视图；有数据的表在 _view 里建。"""
        with self._lock:
            if self._duck is None:
                duck = duckdb.connect(":memory:")
                for name, spec in TABLES.items():
                    if name not in self.manifest["tables"]:
                        cols = ", ".join(f'cast(null as {_DUCK_TYPES[k]}) as "{c}"' for c, k in spec.columns.items())
                        duck.execute(f'create view "{name}" as select * from (select {cols}) where false')
                self._duck = duck
        return self._duck

    def _view(self, name: str) -> None:
        """给一张有数据的表建视图。视图只记文件名，查询时才读，而且只读用到的列。"""
        files = ", ".join(_quote(str(self._local(p))) for p in self.manifest["tables"][name]["partitions"].values())
        duck = self._conn()
        with self._lock:
            if name not in self._views:
                duck.execute(f'create or replace view "{name}" as select * from read_parquet([{files}], union_by_name = true)')
                self._views.add(name)

    def _local(self, entry: dict) -> Path:
        """清单里一个文件在本地的路径。本地没有、有正本：先下载。"""
        path = self.root / entry["path"]
        if not path.exists() and self.origin:
            from . import sync
            sync.fetch(self._origin(), self.root, entry)
        return path

    def _origin(self):
        if self._remote is None:
            from . import sync
            self._remote = sync.remote_of(self.origin)
        return self._remote

    # —— 写 ——

    def begin(self, note: str = "") -> "Txn":
        if self.origin and not (self.writable or _write_ok):
            from quantlab.contracts.errors import StoreReadOnly
            raise StoreReadOnly(f"{self.root} is a copy of {self.origin} and is normally read-only. Writing the source of truth needs "
                                "the pipeline lock: use quantlab.data.mirror.writing() (as ql features push does)")
        return Txn(self, note)

    # —— 版本 ——

    @staticmethod
    def init(root: str | Path) -> "Store":
        """建一个空的数据目录（第一份清单里没有表）。已经是数据目录就直接打开。"""
        root = Path(root)
        if (root / "CURRENT").exists():
            return Store(root)
        manifest = _seal({"tables": {}, "raw": [], "parent": None, "note": "init"})
        _put(root / "manifests" / f"{manifest['version']}.json", _dump(manifest))
        _put(root / "CURRENT", manifest["version"].encode(), overwrite=True)
        return Store(root)

    @staticmethod
    def versions(root: str | Path) -> list[dict]:
        """所有清单，新的在前：[{"version", "created_at", "note", "parent", "current"}]。"""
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
        """把本地数据目录的 CURRENT 指回一个旧版本。文件都还在，所以只是改指针。
        有正本的数据目录不在这里回退：用 mirror.rollback（改的是正本）。"""
        root = Path(root)
        if (root / MARK).exists():
            from quantlab.contracts.errors import StoreReadOnly
            raise StoreReadOnly(f"{root} is a copy of the source of truth: a rollback changes the source of truth, use ql job rollback")
        if not (root / "manifests" / f"{version}.json").exists():
            raise FileNotFoundError(f"Data directory {root} has no version {version}")
        _put(root / "CURRENT", version.encode(), overwrite=True)


class Txn:
    """一次更新。write / append 把文件写出去并记下来，commit 才让它们生效。"""

    def __init__(self, store: Store, note: str = ""):
        self.store, self.note = store, note
        self._changes: dict[tuple[str, str], dict | None] = {}     # (表, 分区) -> 清单条目；None = 删掉这个分区
        self._raw: list[str] = []
        self._closed = False

    def write(self, table: str, df: pd.DataFrame, partition: str | None = None, replace_table: bool = False) -> None:
        """整个替换一张表的分区。
        按年分区的表：partition=None 时按年拆开，各自替换 df 里出现的年份，别的年份不动；
        给了 partition（年份）时 df 必须全在那一年。不分区的表：替换整张表。
        replace_table=True：这张表提交后恰好就是 df，df 里没有的分区被删掉。
        写之前按 TableSpec 校验：列齐全、类型对、主键不重复、known_date 不为空。"""
        self._open()
        spec = _spec(table)
        written = set()
        if spec.by_year:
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
        """按主键并进已有的数据（新行覆盖旧行）。只读出、只重写 df 涉及的分区。每日增量用这个。"""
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
        for partition, new in groups:
            old = self._read_partition(spec, partition)
            merged = new if old.empty else pd.concat([old, new], ignore_index=True)
            merged = merged.drop_duplicates(list(spec.key), keep="last")
            self._write_one(spec, merged, partition)

    def raw(self, endpoint: str, lines: Iterable, source: str = "fmp") -> None:
        """把一批原始响应留档：raw/<source>/<endpoint>/<时刻>.jsonl.gz，一行一个 JSON。不属于任何表，只在清单里登记文件名。
        source：数据从哪来，默认 fmp；Ken French 数据库是 french。"""
        self._open()
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        rel = f"raw/{source}/{endpoint.strip('/')}/{stamp}-{len(self._raw):04d}.jsonl.gz"
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
            for line in lines:
                gz.write(json.dumps(line, ensure_ascii=False, default=str).encode() + b"\n")
        _put(self.store.root / rel, buf.getvalue())
        self._raw.append(rel)

    def preview(self) -> Store:
        """假如现在提交，数据会是什么样：一个只读的 Store。提交前的检查用它。"""
        return Store._staged(self.store, self._manifest())

    def commit(self) -> str:
        """写新清单，切换 CURRENT，返回新版本名。什么都没改时不产生新版本，返回原来的版本名。
        打开之后 CURRENT 被别人改过：抛 StoreConflict，CURRENT 不动。"""
        self._open()
        if not self._changes and not self._raw:
            self._closed = True
            return self.store.version
        manifest = _seal(self._manifest())
        root = self.store.root
        _put(root / "manifests" / f"{manifest['version']}.json", _dump(manifest))
        if self.store.origin:
            self._push(manifest)                     # 正本先换：换不成就停在这里，本地的 CURRENT 也不动
        _swap(root / "CURRENT", manifest["version"].encode(), expect=self.store.version)     # 这一步是切换
        self._closed = True
        return manifest["version"]

    def _push(self, manifest: dict) -> None:
        """把这次写的东西推进正本：数据文件、原始响应、清单，最后换正本的 CURRENT。都是新文件名，写了就不改。"""
        remote, root = self.store._origin(), self.store.root
        files = [e["path"] for e in self._changes.values() if e is not None] + list(self._raw)
        files.append(f"manifests/{manifest['version']}.json")
        for rel in dict.fromkeys(files):
            remote.write(rel, (root / rel).read_bytes(), overwrite=False)
        remote.swap("CURRENT", manifest["version"].encode(), expect=self.store.version)

    def abort(self) -> None:
        """放弃这次更新。已经写出去的数据文件没有清单引用，留给清理任务；原始响应的留档删掉。"""
        for rel in self._raw:
            (self.store.root / rel).unlink(missing_ok=True)
        self._changes, self._raw, self._closed = {}, [], True

    # —— 内部 ——

    def _open(self):
        if self._closed:
            raise RuntimeError("This transaction was already committed or aborted")

    def _partitions(self, table: str) -> dict[str, dict]:
        """这张表现在的分区：清单里的，叠上这次事务里改的。"""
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
        return normalize(duckdb.sql(f"select * from read_parquet([{path}])").df())

    def _write_one(self, spec: TableSpec, df: pd.DataFrame, partition: str) -> None:
        table = spec.arrow(df).sort_by([(k, "ascending") for k in spec.key])    # 校验；排序让同样的内容得到同样的文件
        buf = io.BytesIO()
        pq.write_table(table, buf, compression="zstd")
        data = buf.getvalue()
        digest = hashlib.sha256(data).hexdigest()
        rel = f"{spec.layer}/{spec.name}/{partition}/{digest[:32]}.parquet"
        _put(self.store.root / rel, data)                                       # 已经有这个文件就跳过：内容相同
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
        raise SchemaError(f"Unregistered table: {table} (table schemas are in quantlab/contracts/schemas.py)")
    return TABLES[table]


def _dates(spec: TableSpec, df: pd.DataFrame) -> pd.DataFrame:
    """把日期和时间列统一成 datetime64[ns]，这样新旧数据按主键合并时能对上。返回副本。"""
    df = df.copy()
    for col, kind in spec.columns.items():
        if kind in (D, TIMESTAMP) and col in df.columns:
            df[col] = pd.to_datetime(df[col]).astype("datetime64[ns]")
    return df


def _seal(manifest: dict) -> dict:
    """给清单盖上时间和名字。名字 = 时间 + 内容的哈希，所以不会重名。"""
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


def _swap(path: Path, data: bytes, expect: str) -> None:
    """切换 CURRENT：只有它现在的内容还是 expect（打开时的版本）才写，否则抛 StoreConflict，什么都不改。"""
    current = path.read_text().strip()
    if current != expect:
        raise StoreConflict(f"Opened at version {expect}, but CURRENT is now {current}")
    _put(path, data, overwrite=True)


def _put(path: Path, data: bytes, overwrite: bool = False) -> None:
    """写一个文件：写临时文件再改名，所以别人要么看到旧的、要么看到完整的新的。"""
    if path.exists() and not overwrite:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}-{threading.get_ident()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)
