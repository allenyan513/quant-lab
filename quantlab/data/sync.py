"""正本（桶）和本机数据目录之间搬文件：按需下载一个文件、推新文件、换 CURRENT；整版拉（ql data pull）；清理旧版本（ql data gc）。

远端的写法：gs://<桶名>[/<前缀>] 是存储桶；http(s)://<服务地址> 是线上服务的只读数据入口（/files，quantlab/api/files.py：
没有谷歌云账号的机器用它，只能读，不能写）；别的当作一个本地目录（测试和"从另一台机器拷过来的目录"用）。
数据文件和清单的名字里带内容的哈希，同名就是同样的内容：写了就不改，本地有的不用再下。
远端唯一会被改写的是 CURRENT，用 swap 改：它现在还是 expect 才换，否则 StoreConflict。

整版拉：读远端的 CURRENT（或指定的版本）和清单，只下载本地没有的数据文件，最后才写本地的清单和 CURRENT。
raw 层不同步（大，研究用不到）。

清理：保留最近 keep_days 天的全部清单，再往前每个月留最后一份，CURRENT 指的那份总是留。没被保留的清单删掉；
core/ 和 features/ 下没被任何保留的清单引用、而且超过 min_age_days 天的文件删掉（新的可能是正在进行的更新刚写的）。
先列出要删什么，yes=True 才真删。只清本地目录。
"""
import hashlib
import json
import os
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quantlab.contracts.errors import QuantLabError, StoreConflict, StoreReadOnly

CHUNK = 8 * 1024 * 1024              # 大于 8 MB 的文件分块上传（网络慢也不会整块超时，断了按块重试）
UPLOAD_TIMEOUT = 600                 # 每一次请求（一块）最多等 10 分钟
HTTP_READ_TIMEOUT = 600              # 从数据入口下载：两次收到数据之间最多等 10 分钟


class Remote:
    """远端数据目录：按相对路径读、写文件，列出一个目录下的文件，换 CURRENT。"""

    read_only = False                # True：只能读（HttpRemote），write / swap 抛 StoreReadOnly

    def read(self, rel: str) -> bytes:
        """读一个文件。没有：FileNotFoundError。"""
        raise NotImplementedError

    def stream(self, rel: str) -> Iterator[bytes]:
        """一块一块地读一个文件（线上的数据入口转发大文件用，不整个放进内存）。没有：第一次取的时候 FileNotFoundError。"""
        yield self.read(rel)

    def write(self, rel: str, data: bytes, overwrite: bool = True) -> None:
        """写一个文件。overwrite=False：已经有了、内容相同就不动，内容不同就抛 FileExistsError（写了就不改的东西用）。"""
        raise NotImplementedError

    def names(self, prefix: str) -> list[str]:
        """prefix 下的文件名（相对路径），排好序。"""
        raise NotImplementedError

    def swap(self, rel: str, data: bytes, expect: str) -> None:
        """改写 rel（CURRENT）：它现在的内容还是 expect 才写，否则抛 StoreConflict，什么都不改。"""
        raise NotImplementedError


def gcs_client(project: str | None = None):
    """存储桶的客户端。云上用服务自带的凭据；本机没有那种凭据时，借 gcloud 命令行已经登录的账号
    （gcloud auth print-access-token，一小时有效，够一条命令用）。"""
    import google.auth
    from google.auth.exceptions import DefaultCredentialsError
    from google.cloud import storage  # 只有真的用到存储桶时才导入
    try:
        creds, found = google.auth.default()
        return storage.Client(project=project or found or "quantlab", credentials=creds)
    except DefaultCredentialsError:
        import subprocess

        from google.oauth2.credentials import Credentials
        try:
            token = subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True, text=True, timeout=60,
                                   check=True).stdout.strip()
        except (OSError, subprocess.SubprocessError) as e:
            raise QuantLabError(f"Cannot reach the bucket: no Google credentials on this machine and gcloud is not usable ({type(e).__name__}). Run gcloud auth login first") from None
        return storage.Client(project=project or "quantlab", credentials=Credentials(token))


class LocalRemote(Remote):
    def __init__(self, root: Path):
        self.root = Path(root)

    def write(self, rel: str, data: bytes, overwrite: bool = True) -> None:
        path = self.root / rel
        if not overwrite and path.exists():
            if path.read_bytes() != data:
                raise FileExistsError(f"{rel} already exists with different content: written files never change")
            return
        _put(path, data)

    def read(self, rel: str) -> bytes:
        path = self.root / rel
        if not path.exists():
            raise FileNotFoundError(f"Remote has no {rel}")
        return path.read_bytes()

    def stream(self, rel: str) -> Iterator[bytes]:
        path = self.root / rel
        if not path.is_file():
            raise FileNotFoundError(f"Remote has no {rel}")
        with path.open("rb") as f:
            while chunk := f.read(CHUNK):
                yield chunk

    def names(self, prefix: str) -> list[str]:
        base = self.root / prefix
        return sorted(p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file()) if base.exists() else []

    def swap(self, rel: str, data: bytes, expect: str) -> None:
        now = self.read(rel).decode().strip()
        if now != expect:
            raise StoreConflict(f"Opened at version {expect}, but the source of truth CURRENT is now {now}")
        _put(self.root / rel, data)


class GcsRemote(Remote):
    """bucket：google.cloud.storage.Bucket；测试里传假的（只用到 blob、get_blob、list_blobs）。"""

    def __init__(self, url: str, bucket=None):
        name, _, prefix = url.removeprefix("gs://").partition("/")
        self._bucket = bucket if bucket is not None else gcs_client().bucket(name)
        self._prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""

    def write(self, rel: str, data: bytes, overwrite: bool = True) -> None:
        from google.api_core.exceptions import PreconditionFailed
        blob = self._bucket.blob(self._prefix + rel)
        if len(data) > CHUNK:
            blob.chunk_size = CHUNK
        if overwrite:
            blob.upload_from_string(data, timeout=UPLOAD_TIMEOUT)
            return
        try:
            blob.upload_from_string(data, if_generation_match=0, timeout=UPLOAD_TIMEOUT)    # 只在对象不存在时写
        except PreconditionFailed:
            if blob.download_as_bytes() != data:
                raise FileExistsError(f"The bucket already has {blob.name} with different content: written files never change") from None

    def read(self, rel: str) -> bytes:
        blob = self._bucket.get_blob(self._prefix + rel)
        if blob is None:
            raise FileNotFoundError(f"Remote has no {self._prefix + rel}")
        return blob.download_as_bytes()

    def stream(self, rel: str) -> Iterator[bytes]:
        blob = self._bucket.get_blob(self._prefix + rel)
        if blob is None:
            raise FileNotFoundError(f"Remote has no {self._prefix + rel}")
        with blob.open("rb", chunk_size=CHUNK) as f:
            while chunk := f.read(CHUNK):
                yield chunk

    def names(self, prefix: str) -> list[str]:
        cut = len(self._prefix)
        return sorted(b.name[cut:] for b in self._bucket.list_blobs(prefix=self._prefix + prefix))

    def swap(self, rel: str, data: bytes, expect: str) -> None:
        """读出 CURRENT 的内容和代数（generation），内容还是 expect 才写，而且写的时候带条件"代数没变"。"""
        from google.api_core.exceptions import NotFound, PreconditionFailed
        name = self._prefix + rel
        blob = self._bucket.get_blob(name)
        if blob is None:
            raise StoreConflict(f"The bucket has no {name}: the data directory is not initialized yet, or it was deleted")
        generation = blob.generation
        try:
            now = blob.download_as_bytes(if_generation_match=generation).decode().strip()
        except (PreconditionFailed, NotFound):
            raise StoreConflict(f"{name} was changed by someone else while reading") from None
        if now != expect:
            raise StoreConflict(f"Opened at version {expect}, but the source of truth CURRENT is now {now}")
        try:
            self._bucket.blob(name).upload_from_string(data, if_generation_match=generation)
        except PreconditionFailed:
            raise StoreConflict(f"{name} was changed by someone else while switching (generation is no longer {generation})") from None


class HttpRemote(Remote):
    """线上服务的只读数据入口：GET <服务>/files/<路径> 下载一个文件，GET <服务>/files?prefix= 列文件
    （quantlab/api/files.py）。队员的机器没有谷歌云账号，拿一把只读令牌就能读正本；写不了。
    token 不给：用配置里的 QCLAB_READ_TOKEN，没有再用 QCLAB_API_TOKEN。client：测试里传 FastAPI 的 TestClient。"""

    read_only = True

    def __init__(self, url: str, token: str | None = None, client=None):
        import httpx
        self.base = url.rstrip("/")
        if token is None:
            from quantlab.core import settings as settings_mod
            s = settings_mod.load()
            token = s.read_token or s.api_token
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = client or httpx.Client(timeout=httpx.Timeout(30, read=HTTP_READ_TIMEOUT), follow_redirects=True)
        self._headers = headers

    def _get(self, path: str, **params):
        r = self._client.get(f"{self.base}{path}", params=params or None, headers=self._headers)
        if r.status_code == 401:
            raise QuantLabError(f"Data endpoint {self.base} rejected the token: check QCLAB_READ_TOKEN in .env")
        return r

    def read(self, rel: str) -> bytes:
        r = self._get(f"/files/{rel}")
        if r.status_code == 404:
            raise FileNotFoundError(f"Remote has no {rel}")
        if r.status_code != 200:
            raise QuantLabError(f"Download of {rel} from {self.base} failed: HTTP {r.status_code} {r.text[:200]}")
        return r.content

    def names(self, prefix: str) -> list[str]:
        r = self._get("/files", prefix=prefix)
        if r.status_code != 200:
            raise QuantLabError(f"Listing {prefix} from {self.base} failed: HTTP {r.status_code} {r.text[:200]}")
        return r.json()["names"]

    def write(self, rel: str, data: bytes, overwrite: bool = True) -> None:
        raise StoreReadOnly(f"{self.base} is a read-only data endpoint, cannot write {rel}: only the online service writes the source of truth")

    def swap(self, rel: str, data: bytes, expect: str) -> None:
        raise StoreReadOnly(f"{self.base} is a read-only data endpoint, cannot change {rel}: only the online service writes the source of truth")


def read_only(spec: str | None) -> bool:
    """这个远端是不是只读的数据入口（不用真的连上去就能判断）。"""
    return bool(spec) and spec.startswith(("http://", "https://"))


def remote_of(spec: str) -> Remote:
    if spec.startswith("gs://"):
        return GcsRemote(spec)
    if read_only(spec):
        return HttpRemote(spec)
    return LocalRemote(Path(spec.removeprefix("file://")))


def fetch(remote: Remote, local: Path, entry: dict) -> int:
    """把清单里的一个数据文件下载到本地数据目录 local（同样的相对路径），核对 sha256。返回字节数。"""
    data = remote.read(entry["path"])
    if entry.get("sha256") and hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise QuantLabError(f"Downloaded {entry['path']} does not match the checksum in the manifest")
    _put(Path(local) / entry["path"], data)
    return len(data)


@dataclass
class PullReport:
    version: str
    downloaded: int = 0
    skipped: int = 0
    bytes: int = 0
    tables: list[str] = field(default_factory=list)


def pull(remote: str | Remote, local: Path, version: str | None = None, tables: Sequence[str] | None = None,
         log=print) -> PullReport:
    """把远端的一个版本拉到本地 local。返回报告，report.version 和远端的版本名一样。
    tables：只拉这几张表；这时本地的清单里只有这几张表（别的表在本地读不到）。"""
    src = remote if isinstance(remote, Remote) else remote_of(remote)
    local = Path(local)
    version = version or src.read("CURRENT").decode().strip()
    manifest = json.loads(src.read(f"manifests/{version}.json"))
    if tables is not None:
        missing = sorted(set(tables) - set(manifest["tables"]))
        if missing:
            raise QuantLabError(f"Remote version {version} does not have these tables: {missing}")
        manifest = {**manifest, "tables": {t: v for t, v in manifest["tables"].items() if t in set(tables)},
                    "partial": sorted(tables)}
    report = PullReport(version, tables=sorted(manifest["tables"]))
    for name, t in manifest["tables"].items():
        for entry in t["partitions"].values():
            path = local / entry["path"]
            if path.exists():
                report.skipped += 1
                continue
            report.bytes += fetch(src, local, entry)
            report.downloaded += 1
        log(f"  {name}: {len(t['partitions'])} files")
    _put(local / "manifests" / f"{version}.json", json.dumps(manifest, ensure_ascii=False, indent=1).encode())
    _put(local / "CURRENT", version.encode())               # 最后一步：文件都到了才切换
    return report


@dataclass
class GcReport:
    keep: list[str] = field(default_factory=list)            # 保留的清单
    drop_manifests: list[str] = field(default_factory=list)  # 要删的清单
    drop_files: list[str] = field(default_factory=list)      # 要删的数据文件（相对路径）
    bytes: int = 0
    deleted: bool = False


def gc(root: Path, keep_days: int = 30, min_age_days: int = 7, yes: bool = False,
       now: datetime | None = None) -> GcReport:
    """清理旧版本。先列出要删什么；yes=True 才真删。"""
    root = Path(root)
    now = now or datetime.now(UTC)
    current = (root / "CURRENT").read_text().strip()
    manifests = {}
    for p in (root / "manifests").glob("*.json"):
        m = json.loads(p.read_text())
        manifests[m["version"]] = m
    cut = now - timedelta(days=keep_days)
    keep = {current}
    month_last: dict[str, tuple[str, str]] = {}
    for v, m in manifests.items():
        made = _when(m["created_at"])
        if made >= cut:
            keep.add(v)
        else:
            month = made.strftime("%Y-%m")
            if month not in month_last or m["created_at"] > month_last[month][0]:
                month_last[month] = (m["created_at"], v)
    keep |= {v for _, v in month_last.values()}
    used = {e["path"] for v in keep for t in manifests[v]["tables"].values() for e in t["partitions"].values()}
    report = GcReport(keep=sorted(keep), drop_manifests=sorted(set(manifests) - keep))
    old = (now - timedelta(days=min_age_days)).timestamp()
    for layer in ("core", "features"):
        for p in (root / layer).rglob("*.parquet") if (root / layer).exists() else []:
            rel = p.relative_to(root).as_posix()
            if rel not in used and p.stat().st_mtime < old:
                report.drop_files.append(rel)
                report.bytes += p.stat().st_size
    report.drop_files.sort()
    if yes:
        for rel in report.drop_files:
            (root / rel).unlink(missing_ok=True)
        for v in report.drop_manifests:
            (root / "manifests" / f"{v}.json").unlink(missing_ok=True)
        report.deleted = True
    return report


def _when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def _put(path: Path, data: bytes) -> None:
    """写临时文件再改名。临时文件名带上进程和线程：服务里几个请求同时下载同一个文件时各写各的，
    不会一个改名后另一个找不到自己的临时文件（2026-11-25 线上后台报过 FileNotFoundError）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}-{threading.get_ident()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)
