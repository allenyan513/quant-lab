"""本地数据目录和正本（桶）：线上和本机同一套（Allen 2026-11-22）。

数据只有一份，正本在桶里（配置 QUANTLAB_DATA_ORIGIN，例如 gs://quantlab-data-703253475033）。线上的服务和本机
都一样：QUANTLAB_DATA 是本地盘上的一个目录，当正本的缓存用。

    ensure_fresh(settings)      打开数据前调：正本有新版本就把新的清单拿下来、切过去。数据文件不在这里下载，
                                Store 读到哪张表（哪个分区）才下载哪个文件。FRESH_SECONDS 内问过正本就不再问。
    写                           有正本的数据目录默认只读。写要拿着流水线的锁：writing(settings)；
                                每日流水线自己拿着锁，用 Store(root, writable=True)。提交时 Store 自己推正本（store.py）。
    rollback(settings, version) 把正本的 CURRENT 指回一个旧版本（拿着锁）。
    upload(settings, path)      本机产生、不归清单管的文件（runs/<运行>/、models/<版本>/）传进正本。
    local_file / local_dir      反过来：runs/、models/ 下的东西本地没有就从正本下载（后台看回测、线上读模型文件）。

没配正本的地方（测试、假数据）这些都不做，数据目录就是普通的本地目录。正本也可以写成一个目录的路径（测试用）。

**只读的正本**（2026-11-25）：正本配成线上服务的地址（https://…，只读的数据入口 /files）的机器只能读。
writing、rollback 直接拒绝；upload 不传，东西只留在本机。队员的机器都这样配，改不了线上的数据。
"""
import json
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from quantlab.contracts.errors import QuantLabError, StoreReadOnly

from . import store as store_mod
from . import sync

MARK = store_mod.MARK              # 数据目录里的标记文件：内容是正本的地址
STAMP = ".synced"                  # 上一次问正本的时间（文件的修改时间）
FRESH_SECONDS = 60                 # 问一次正本只是读一个小文件；线上流水线提交以后，后台一分钟内就能看到


def _err(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def enabled(settings) -> bool:
    """这台机器的数据目录有没有正本。"""
    return bool(getattr(settings, "data_origin", None))


def read_only(settings) -> bool:
    """这台机器的正本是不是只读的数据入口。"""
    return enabled(settings) and sync.read_only(settings.data_origin)


def _refuse_write(settings, what: str) -> None:
    if read_only(settings):
        raise StoreReadOnly(f"Local data is a read-only copy of {settings.data_origin}, cannot {what}: only the online service writes "
                            "the source of truth (merge the code to main and it runs in the cloud)")


def ensure_fresh(settings, force: bool = False, log=_err) -> str | None:
    """让本地的 CURRENT 和正本一致，返回本地现在的版本（没配正本返回 None，什么都不做）。
    正本有本地没有的清单都拿下来（数据检查要看最近几份清单，后台要列版本）。
    连不上正本：打一行提醒，接着用本地已有的版本。"""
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
            got = _manifests(remote, root)
            sync._put(current, latest.encode())                  # 清单都在了才切
            log(f"Data: synced with {origin} to {latest} ({got} new manifests; data files download when used)")
            local = latest
        stamp.touch()
    except Exception as e:  # noqa: BLE001 —— 断网、没登录 gcloud：不拦着干活，说清楚用的是哪一版
        log(f"Data: could not reach the source of truth {origin} ({type(e).__name__}: {str(e)[:120]}), using local version {local or '(none yet)'}")
    return local


def _manifests(remote, root: Path) -> int:
    """正本有、本地没有的清单拿下来。返回拿了几份。"""
    have = {p.name for p in (root / "manifests").glob("*.json")} if (root / "manifests").exists() else set()
    got = 0
    for rel in remote.names("manifests/"):
        if rel.endswith(".json") and Path(rel).name not in have:
            sync._put(root / rel, remote.read(rel))
            got += 1
    return got


@contextmanager
def writing(settings, connect=None):
    """拿着流水线的锁往正本里写表：先和正本对齐，块里打开的 Store 可以 begin / commit，提交时推正本。
    没配正本：什么都不做（就是普通的本地写）。拿不到锁就报错，不硬写。
    connect：() -> 数据库连接的上下文管理器，默认按 settings 连；测试里传自己的。"""
    if not enabled(settings):
        yield
        return
    _refuse_write(settings, "write tables to the source of truth")
    if store_mod._write_ok:
        raise QuantLabError("A write is already in progress")
    with _locked(settings, connect):
        ensure_fresh(settings, force=True)
        store_mod._write_ok = True
        try:
            yield
        finally:
            store_mod._write_ok = False


def rollback(settings, version: str, connect=None) -> None:
    """把正本的 CURRENT 指回一个旧版本（拿着锁），再让本地对齐。文件都还在，所以只是改指针。"""
    _refuse_write(settings, "roll back the source of truth")
    with _locked(settings, connect):
        remote = sync.remote_of(settings.data_origin)
        try:
            json.loads(remote.read(f"manifests/{version}.json"))
        except FileNotFoundError:
            raise QuantLabError(f"The source of truth has no version {version}") from None
        now = remote.read("CURRENT").decode().strip()
        remote.swap("CURRENT", version.encode(), expect=now)
        ensure_fresh(settings, force=True)


@contextmanager
def _locked(settings, connect=None):
    from quantlab.core import db
    from quantlab.jobs.daily import PIPELINE_LOCK  # 写数据仓库和每日流水线用同一把锁

    if connect is None:
        url = settings.db_url()

        def connect():
            return db.connect(url)
    with connect() as conn, db.advisory_lock(conn, PIPELINE_LOCK) as got:
        if not got:
            raise QuantLabError("The daily pipeline (or another job that writes data) is running, so the write lock is taken. Try again when it finishes")
        yield


def _origin_of(root: Path):
    mark = Path(root) / MARK
    return sync.remote_of(mark.read_text().strip()) if mark.exists() else None


def local_file(root: str | Path, rel: str) -> Path:
    """数据目录 root 下的一个文件（比如 models/short_v1/model.json.gz）。本地没有、有正本：先下载。
    正本里也没有：返回本地路径，由调用方报"文件不在"。"""
    path = Path(root) / rel
    remote = None if path.exists() else _origin_of(root)
    if remote is not None:
        try:
            sync._put(path, remote.read(rel))
        except FileNotFoundError:
            pass
    return path


def local_dir(root: str | Path, rel: str) -> Path:
    """数据目录 root 下的一个目录（比如 runs/<运行>/）。有正本、还没下载过：把它下面的文件都下载下来。
    下载完放一个 .fetched，以后不再问正本（运行目录传进正本以后就不再变）。"""
    path = Path(root) / rel
    remote = None if (path / ".fetched").exists() else _origin_of(root)
    if remote is not None:
        names = remote.names(rel.rstrip("/") + "/")
        for name in names:
            if not (Path(root) / name).exists():
                sync._put(Path(root) / name, remote.read(name))
        if names:
            (path / ".fetched").touch()
    return path


def upload(settings, path: str | Path, log=_err) -> int:
    """把数据目录下的一个文件或目录传进正本（同样的相对路径）。返回传了几个文件。没配正本返回 0。
    只给 runs/、models/、results/ 这类"本机产生、不在清单里"的东西用；表的数据由 Store 提交时推。"""
    if not enabled(settings):
        return 0
    root, path = Path(settings.data_root).absolute(), Path(path).absolute()
    rel = path.relative_to(root)
    if read_only(settings):
        log(f"Data: {rel} stays local (the source of truth {settings.data_origin} is a read-only endpoint, nothing is uploaded)")
        return 0
    if rel.parts[0] not in ("runs", "models", "results"):
        raise QuantLabError(f"{rel} cannot be uploaded this way: only files under runs/, models/ and results/ can")
    remote = sync.remote_of(settings.data_origin)
    files = [path] if path.is_file() else sorted(f for f in path.rglob("*") if f.is_file())
    for f in files:
        # 模型文件、策略每天的结果写了就不改：桶里已经有、内容不同就报错，不覆盖（results/ 的 index.json 除外）
        name = f.relative_to(root).as_posix()
        keep = rel.parts[0] == "models" or (rel.parts[0] == "results" and f.name != "index.json")
        remote.write(name, f.read_bytes(), overwrite=not keep)
    log(f"Data: uploaded {rel} to {settings.data_origin} ({len(files)} files)")
    return len(files)
