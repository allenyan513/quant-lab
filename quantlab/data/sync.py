"""本地同步（ql data pull）和清理旧版本（ql data gc）。

同步：读远端的 CURRENT（或指定的版本）和清单，只下载本地没有的数据文件，最后才写本地的清单和 CURRENT。
文件名里带内容的哈希，同名就是同样的内容，所以本地有的不用再下；中断了重跑即可。下载后核对 sha256。
raw 层不同步（大，研究用不到）。本地不往远端写。

远端的写法：gs://<桶名>[/<前缀>] 是存储桶；别的当作一个本地目录（测试和"从另一台机器拷过来的目录"用）。

清理：保留最近 keep_days 天的全部清单，再往前每个月留最后一份，CURRENT 指的那份总是留。没被保留的清单删掉；
core/ 和 features/ 下没被任何保留的清单引用、而且超过 min_age_days 天的文件删掉（新的可能是正在进行的更新刚写的）。
先列出要删什么，yes=True 才真删。
"""
import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quantlab.contracts.errors import QuantLabError


class Remote:
    """远端数据目录：按相对路径读文件。"""

    def read(self, rel: str) -> bytes:
        raise NotImplementedError


    def write(self, rel: str, data: bytes, overwrite: bool = True) -> None:
        """写一个文件。overwrite=False：已经有了、内容相同就不动，内容不同就抛 FileExistsError（写了就不改的东西用）。"""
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
            raise QuantLabError(f"连不上存储桶：本机没有 Google 的凭据，gcloud 也用不了（{type(e).__name__}）。先 gcloud auth login") from None
        return storage.Client(project=project or "quantlab", credentials=Credentials(token))


class LocalRemote(Remote):
    def __init__(self, root: Path):
        self.root = Path(root)

    def write(self, rel: str, data: bytes, overwrite: bool = True) -> None:
        path = self.root / rel
        if not overwrite and path.exists():
            if path.read_bytes() != data:
                raise FileExistsError(f"{rel} 已经有了，而且内容不同：写了就不改")
            return
        _put(path, data)

    def read(self, rel: str) -> bytes:
        path = self.root / rel
        if not path.exists():
            raise FileNotFoundError(f"远端没有 {rel}")
        return path.read_bytes()


class GcsRemote(Remote):
    def __init__(self, url: str):
        bucket, _, prefix = url.removeprefix("gs://").partition("/")
        self._bucket = gcs_client().bucket(bucket)
        self._prefix = prefix.strip("/")

    def write(self, rel: str, data: bytes, overwrite: bool = True) -> None:
        from google.api_core.exceptions import PreconditionFailed
        blob = self._bucket.blob(f"{self._prefix}/{rel}" if self._prefix else rel)
        if overwrite:
            blob.upload_from_string(data)
            return
        try:
            blob.upload_from_string(data, if_generation_match=0)        # 只在对象不存在时写
        except PreconditionFailed:
            if blob.download_as_bytes() != data:
                raise FileExistsError(f"桶里已经有 {blob.name}，而且内容不同：写了就不改") from None

    def read(self, rel: str) -> bytes:
        name = f"{self._prefix}/{rel}" if self._prefix else rel
        blob = self._bucket.blob(name)
        if not blob.exists():
            raise FileNotFoundError(f"远端没有 {name}")
        return blob.download_as_bytes()


def remote_of(spec: str) -> Remote:
    return GcsRemote(spec) if spec.startswith("gs://") else LocalRemote(Path(spec.removeprefix("file://")))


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
            raise QuantLabError(f"远端的版本 {version} 里没有这些表：{missing}")
        manifest = {**manifest, "tables": {t: v for t, v in manifest["tables"].items() if t in set(tables)},
                    "partial": sorted(tables)}
    report = PullReport(version, tables=sorted(manifest["tables"]))
    for name, t in manifest["tables"].items():
        for entry in t["partitions"].values():
            path = local / entry["path"]
            if path.exists():
                report.skipped += 1
                continue
            data = src.read(entry["path"])
            if entry.get("sha256") and hashlib.sha256(data).hexdigest() != entry["sha256"]:
                raise QuantLabError(f"{entry['path']} 下载下来的内容和清单里的校验和对不上")
            _put(path, data)
            report.downloaded += 1
            report.bytes += len(data)
        log(f"  {name}：{len(t['partitions'])} 个文件")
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
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)
