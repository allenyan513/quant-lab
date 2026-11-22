"""本机的数据目录是桶的只读副本（Allen 2026-11-22）。

数据只有一份，正本在桶里（配置 QUANTLAB_DATA_ORIGIN，例如 gs://quantlab-data-703253475033）。每日更新只在线上跑。
本机的 data/ 是它的副本：

    ensure_fresh(settings)      打开数据前调：桶里有新版本就下载新增的文件再切过去。一小时内对齐过就不再问桶。
                                命令行（quantlab/cli.py）和 notebook（research.read.open_store）都会调。
    只读                         对齐时在数据目录里放一个 MIRROR 标记；有这个标记的目录，Store.begin() 直接报错。
    upload(settings, path)      本机产生的文件（runs/<运行>/、models/<版本>/）传进桶。
    writing(settings)           本机往正本里写表（只有研究用的因子表这一种情况）：拿每日流水线的那把锁，
                                先对齐，写的每个文件同时进桶和本机，结束时放锁。拿不到锁就报错，不硬写。

云上（QUANTLAB_DATA_BUCKET 有值：数据目录就是挂载的桶）和没配正本的地方（测试、假数据）这些都不做。
正本也可以写成一个目录的路径（测试用）。
"""
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from quantlab.contracts.errors import QuantLabError, StoreConflict

from . import sync

MARK = "MIRROR"                    # 数据目录里的标记文件：这个目录是副本，内容是正本的地址
STAMP = ".synced"                  # 上一次问桶的时间（文件的修改时间）
FRESH_SECONDS = 3600


def _err(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def is_mirror(root: str | Path) -> bool:
    return (Path(root) / MARK).exists()


def enabled(settings) -> bool:
    """这台机器的数据目录是不是副本：配了正本，而且数据目录不是挂载的桶本身。"""
    return bool(getattr(settings, "data_origin", None)) and not settings.data_bucket


def ensure_fresh(settings, force: bool = False, log=_err) -> str | None:
    """让本机的数据目录和正本一致，返回本机现在的版本（没配正本返回 None，什么都不做）。
    连不上正本：打一行提醒，接着用本机已有的版本。"""
    if not enabled(settings):
        return None
    root, origin = Path(settings.data_root), settings.data_origin
    root.mkdir(parents=True, exist_ok=True)
    (root / MARK).write_text(origin + "\n")
    current = root / "CURRENT"
    local = current.read_text().strip() if current.exists() else None
    stamp = root / STAMP
    if not force and local and stamp.exists() and time.time() - stamp.stat().st_mtime < FRESH_SECONDS:
        return local
    try:
        remote = sync.remote_of(origin)
        latest = remote.read("CURRENT").decode().strip()
        if latest != local:
            report = sync.pull(remote, root, log=lambda *_: None)
            log(f"数据：从 {origin} 对齐到 {latest}（下载 {report.downloaded:,} 个文件，{report.bytes / 1e6:,.1f} MB）")
            local = latest
        stamp.touch()
    except Exception as e:  # noqa: BLE001 —— 断网、没登录 gcloud：不拦着干活，说清楚用的是哪一版
        log(f"数据：没连上正本 {origin}（{type(e).__name__}: {str(e)[:120]}），用本机的版本 {local or '（还没有）'}")
    return local


def upload(settings, path: str | Path, log=_err) -> int:
    """把数据目录下的一个文件或目录传进正本（同样的相对路径）。返回传了几个文件。没配正本返回 0。
    只给 runs/、models/ 这类"本机产生、不在清单里"的东西用；表的数据走 writing。"""
    if not enabled(settings):
        return 0
    root, path = Path(settings.data_root).absolute(), Path(path).absolute()
    rel = path.relative_to(root)
    if rel.parts[0] not in ("runs", "models"):
        raise QuantLabError(f"{rel} 不能这样传：只有 runs/ 和 models/ 下的东西可以")
    remote = sync.remote_of(settings.data_origin)
    files = [path] if path.is_file() else sorted(f for f in path.rglob("*") if f.is_file())
    for f in files:
        # 模型文件写了就不改（线上打分核对 sha256）：桶里已经有、内容不同就报错，不覆盖
        remote.write(f.relative_to(root).as_posix(), f.read_bytes(), overwrite=rel.parts[0] != "models")
    log(f"数据：{rel} 已传到 {settings.data_origin}（{len(files)} 个文件）")
    return len(files)


class _DirTarget:
    """正本是一个目录时的写法（测试用）：和 jobs.gcs.BucketWriter 一样的 put / swap。"""

    def __init__(self, root: Path, other: Path):
        self.root, self.other = Path(root).absolute(), Path(other)

    def _at(self, path) -> Path:
        return self.other / Path(path).absolute().relative_to(self.root)

    def put(self, path, data: bytes, overwrite: bool = False) -> None:
        _local_put(self._at(path), data, overwrite)

    def swap(self, path, data: bytes, expect: str) -> None:
        at = self._at(path)
        now = at.read_text().strip()
        if now != expect:
            raise StoreConflict(f"打开时的版本是 {expect}，现在正本的 CURRENT 是 {now}")
        _local_put(at, data, overwrite=True)


class MirrorWriter:
    """写的每个文件先进正本、再进本机，所以写完本机就是对齐的。先正本后本机：正本没写成，本机也不会多出东西。"""

    def __init__(self, root: Path, target):
        self.root, self.target = Path(root), target

    def put(self, path, data: bytes, overwrite: bool = False) -> None:
        self.target.put(path, data, overwrite)
        _local_put(Path(path), data, overwrite)

    def swap(self, path, data: bytes, expect: str) -> None:
        self.target.swap(path, data, expect)
        _local_put(Path(path), data, overwrite=True)


def _local_put(path: Path, data: bytes, overwrite: bool) -> None:
    if path.exists() and not overwrite:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}-{threading.get_ident()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _target(settings):
    origin, root = settings.data_origin, Path(settings.data_root)
    if not origin.startswith("gs://"):
        return _DirTarget(root, Path(origin.removeprefix("file://")))
    from quantlab.jobs.gcs import BucketWriter  # 只有真的往桶里写时才导入
    name, _, prefix = origin.removeprefix("gs://").partition("/")
    return BucketWriter(root, sync.gcs_client(settings.gcp_project).bucket(name), prefix)


@contextmanager
def writing(settings, connect=None):
    """本机往正本里写表。没配正本：什么都不做（就是普通的本地写）。
    connect：() -> 数据库连接的上下文管理器，默认按 settings 连；测试里传自己的。"""
    if not enabled(settings):
        yield
        return
    from quantlab.core import db
    from quantlab.data import store as store_mod
    from quantlab.jobs.daily import PIPELINE_LOCK  # 写数据仓库和每日流水线用同一把锁

    if connect is None:
        url = settings.db_url()

        def connect():
            return db.connect(url)
    with connect() as conn, db.advisory_lock(conn, PIPELINE_LOCK) as got:
        if not got:
            raise QuantLabError("每日流水线（或另一个写数据的任务）正在跑，拿不到写数据的锁。等它跑完再试")
        if store_mod._writer is not None:
            raise QuantLabError("已经有一个写入在进行")
        ensure_fresh(settings, force=True)
        store_mod._writer = MirrorWriter(Path(settings.data_root), _target(settings))
        try:
            yield
        finally:
            store_mod._writer = None
