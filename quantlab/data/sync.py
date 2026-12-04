"""Moving files between the master copy (the bucket) and the local data directory: download one file on demand, push new
files, swap CURRENT; pull a whole version (ql data pull); clean up old versions (ql admin data gc).

Remote spellings: gs://<bucket>[/<prefix>] is a storage bucket; http(s)://<service address> is the online service's
read-only data entry (/files, quantlab/api/files.py:
used by machines without a Google Cloud account; read only, except write-once runs/); anything else is treated as a local directory
(used by tests and "a directory copied from another machine").
Names of data files and manifests contain a content hash, so the same name means the same content: never changed once
written, and what is already local need not be downloaded again.
The only things on the remote that get rewritten are results/<id>/index.json (each day's list) and CURRENT, changed with swap: it is swapped only if it is still
expect, otherwise StoreConflict.

Listing the remote's versions (ql data versions): versions() reads its manifests, newest first, so one can be pulled with
pull(version=...).

Pulling a whole version: read the remote CURRENT (or the given version) and the manifest, download only the data files
not present locally, and write the local manifest and CURRENT last.
The raw layer (raw/<source>/<endpoint>/<time>.jsonl.gz, the archived FMP and Ken French responses) is not part of a
version: pull leaves it out, and pull_raw (ql data pull --raw) fetches it on request, filtered by endpoint and day.

Cleanup: keep all manifests of the last keep_days days, then keep the last one of each month further back, and always
keep the one CURRENT points to. Manifests not kept are deleted;
files under core/ and features/ that no kept manifest references and are older than min_age_days days are deleted (new
ones may have just been written by an update in progress).
It first lists what would be deleted, and deletes for real only with yes=True. Cleans the local directory only.
"""
import gzip
import hashlib
import json
import os
import re
import threading
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from quantlab.core.errors import QuantLabError, StoreConflict, StoreReadOnly

# files larger than 8 MB are uploaded in chunks (a slow network will not time out on the whole file, and a drop retries
# by chunk)
CHUNK = 8 * 1024 * 1024
UPLOAD_TIMEOUT = 600                 # each request (one chunk) waits at most 10 minutes
HTTP_READ_TIMEOUT = 600              # downloading from the data entry: at most 10 minutes between two receipts of data


class Remote:
    """Remote data directory: read and write files by relative path, list the files under a directory, swap CURRENT."""

    read_only = False                # True: read only (HttpRemote); write / swap raise StoreReadOnly

    def read(self, rel: str) -> bytes:
        """Read a file. If missing: FileNotFoundError."""
        raise NotImplementedError

    def stream(self, rel: str) -> Iterator[bytes]:
        """Read a file chunk by chunk (used by the online data entry to forward large files, without holding the whole
        thing in memory). If missing: FileNotFoundError on the first fetch."""
        yield self.read(rel)

    def write(self, rel: str, data: bytes, overwrite: bool = True) -> None:
        """Write a file. overwrite=False: if it is already there with the same content, leave it; if the content differs
        raise FileExistsError (for things that are never changed once written)."""
        raise NotImplementedError

    def names(self, prefix: str) -> list[str]:
        """File names under prefix (relative paths), sorted."""
        raise NotImplementedError

    def swap(self, rel: str, data: bytes, expect: str) -> None:
        """Rewrite rel (CURRENT): write only if its current content is still expect, otherwise raise StoreConflict and
        change nothing."""
        raise NotImplementedError


def gcs_client(project: str | None = None):
    """Storage bucket client. In the cloud it uses the service's own credentials; where a machine does not have those,
    it borrows the account already logged in to the gcloud command line
    (gcloud auth print-access-token, valid for one hour, enough for one command)."""
    import google.auth
    from google.auth.exceptions import DefaultCredentialsError
    from google.cloud import storage  # imported only when a bucket is really used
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
    """bucket: google.cloud.storage.Bucket; tests pass a fake (only blob, get_blob, list_blobs are used)."""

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
            # write only when the object does not exist
            blob.upload_from_string(data, if_generation_match=0, timeout=UPLOAD_TIMEOUT)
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
        """Read the content and generation of CURRENT, and write only if the content is still expect, with the condition
        "generation unchanged" on the write."""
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
    """The online service's read-only data entry: GET <service>/files/<path> downloads a file, GET
    <service>/files?prefix= lists files
    (quantlab/api/files.py). Teammates' machines have no Google Cloud account; with a read-only token they can read the
    master copy, and add the files of their own registered runs (runs/<run_id>/, write-once; 2026-11-29) but write nothing else.
    token not given: use QCLAB_READ_TOKEN from the config, otherwise QCLAB_API_TOKEN. client: tests pass FastAPI's
    TestClient."""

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
        """Only a file of a run directory (PUT /files/runs/...): the service keeps the first copy, so overwrite is not possible here."""
        if not rel.startswith("runs/"):
            raise StoreReadOnly(f"{self.base} is a read-only data endpoint, cannot write {rel}: only the online service writes the source of truth")
        r = self._client.put(f"{self.base}/files/{rel}", content=data, headers=self._headers)
        if r.status_code == 401:
            raise QuantLabError(f"Data endpoint {self.base} rejected the token: check QCLAB_READ_TOKEN in .env")
        if r.status_code == 409:
            raise FileExistsError(r.json().get("detail") or f"{rel} already exists with other content")
        if r.status_code != 200:
            raise QuantLabError(f"Upload of {rel} to {self.base} failed: HTTP {r.status_code} {r.text[:200]}")

    def swap(self, rel: str, data: bytes, expect: str) -> None:
        raise StoreReadOnly(f"{self.base} is a read-only data endpoint, cannot change {rel}: only the online service writes the source of truth")


def read_only(spec: str | None) -> bool:
    """Whether this remote is a read-only data entry (can be judged without actually connecting)."""
    return bool(spec) and spec.startswith(("http://", "https://"))


def remote_of(spec: str) -> Remote:
    if spec.startswith("gs://"):
        return GcsRemote(spec)
    if read_only(spec):
        return HttpRemote(spec)
    return LocalRemote(Path(spec.removeprefix("file://")))


def fetch(remote: Remote, local: Path, entry: dict) -> int:
    """Download one data file from the manifest into the local data directory local (same relative path), and verify
    sha256. Returns the number of bytes."""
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
    """Pull a version from the remote into local. Returns a report; report.version equals the remote version name.
    tables: pull only these tables; the local manifest then holds only these tables (other tables cannot be read
    locally)."""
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
    _put(local / "CURRENT", version.encode())               # last step: switch only when all files have arrived
    return report


def versions(remote: str | Remote, limit: int | None = 20) -> list[dict]:
    """The remote's versions, newest first: [{"version", "created_at", "note", "current"}] (current: the one its CURRENT points
    to). Only about the newest `limit` manifests are read (one request each): a version name starts with its UTC minute
    (2026-12-03T2228Z-5e2a33), which orders them except within one minute, so every name sharing the cut-off minute is read too."""
    src = remote if isinstance(remote, Remote) else remote_of(remote)
    current = src.read("CURRENT").decode().strip()
    names = sorted((n.rsplit("/", 1)[-1].removesuffix(".json") for n in src.names("manifests/") if n.endswith(".json")),
                   reverse=True)
    if limit is not None and len(names) > limit:
        minute = names[limit - 1].split("-", 3)[:3]                   # the name up to its hash: year, month, day+time
        names = [n for i, n in enumerate(names) if i < limit or n.split("-", 3)[:3] == minute]
    out = []
    for name in names:
        m = json.loads(src.read(f"manifests/{name}.json"))
        out.append({"version": m["version"], "created_at": m["created_at"], "note": english_note(m.get("note", "")),
                    "current": m["version"] == current})
    return sorted(out, key=lambda v: (v["created_at"], v["version"]), reverse=True)[:limit]


# Manifests written before the repo went English (2026-11-26) carry Chinese notes. A manifest never changes (its name is its
# content's hash), so the notes are translated when shown. These are every shape the writers of that time used.
_OLD_NOTES = (
    (re.compile(r"^每日更新 (.+)$"), r"Daily update \1"),
    (re.compile(r"^因子表 (.+)（每日流水线）$"), r"features \1 (daily pipeline)"),
    (re.compile(r"^因子表 (.+)（([DM])）$"), r"features \1 (\2)"),
    (re.compile(r"^回补因子表：(.+)（本机算，一次推上去）$"), r"features backfill: \1 (computed on a laptop, pushed at once)"),
)


def english_note(note: str) -> str:
    """A version's note in English: the old Chinese ones translated, anything else as it is."""
    for pattern, english in _OLD_NOTES:
        if pattern.match(note):
            return pattern.sub(english, note)
    return note


RAW = "raw/"
RAW_NAME = re.compile(r"^raw/(?P<source>[^/]+)/(?P<endpoint>.+)/(?P<stamp>\d{8}T\d{6}Z)-\d+\.jsonl\.gz$")


@dataclass
class RawReport:
    downloaded: int = 0
    skipped: int = 0
    bytes: int = 0
    endpoints: list[str] = field(default_factory=list)


def raw_names(remote: Remote, endpoints: Sequence[str] | None = None, first: date | None = None,
              last: date | None = None) -> list[str]:
    """The archived responses on the remote, as relative paths: raw/<source>/<endpoint>/<time>-<n>.jsonl.gz.
    endpoints: only these (an endpoint also takes the folders under it: historical-price-eod includes
    historical-price-eod/non-split-adjusted). first / last: only files archived on these UTC days (inclusive).
    Progress files such as raw/_load.json are not archived responses and are left out."""
    want = [e.strip("/") for e in endpoints or []]
    out = []
    for rel in remote.names(RAW):
        m = RAW_NAME.match(rel)
        if m is None:
            continue
        if want and not any(m["endpoint"] == e or m["endpoint"].startswith(e + "/") for e in want):
            continue
        day = datetime.strptime(m["stamp"], "%Y%m%dT%H%M%SZ").date()
        if (first and day < first) or (last and day > last):
            continue
        out.append(rel)
    return out


def pull_raw(remote: str | Remote, local: Path, endpoints: Sequence[str] | None = None, first: date | None = None,
             last: date | None = None, log=print) -> RawReport:
    """Download the archived responses (raw_names) not already in local. A raw file is written once under a name with
    its time, so one already here is the same file. The manifest has no checksum for them: each download must
    decompress whole before it is written."""
    src = remote if isinstance(remote, Remote) else remote_of(remote)
    local = Path(local)
    names = raw_names(src, endpoints, first, last)
    count = Counter(RAW_NAME.match(n)["endpoint"] for n in names)
    report = RawReport(endpoints=sorted(count))
    for rel in names:
        if (local / rel).exists():
            report.skipped += 1
            continue
        data = src.read(rel)
        try:
            gzip.decompress(data)
        except (OSError, EOFError) as e:
            raise QuantLabError(f"Downloaded {rel} is not a whole gzip file ({e}): run the pull again") from None
        _put(local / rel, data)
        report.downloaded += 1
        report.bytes += len(data)
    for e in report.endpoints:
        log(f"  raw {e}: {count[e]} files")
    return report


@dataclass
class GcReport:
    keep: list[str] = field(default_factory=list)            # manifests kept
    drop_manifests: list[str] = field(default_factory=list)  # manifests to delete
    drop_files: list[str] = field(default_factory=list)      # data files to delete (relative paths)
    bytes: int = 0
    deleted: bool = False


def gc(root: Path, keep_days: int = 30, min_age_days: int = 7, yes: bool = False,
       now: datetime | None = None) -> GcReport:
    """Clean up old versions. First list what would be deleted; delete for real only with yes=True."""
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
    """Write a temp file then rename. The temp file name carries the process and thread: when several requests in the
    service download the same file at once, each writes its own,
    and one renaming first will not leave another unable to find its own temp file (the online console reported
    FileNotFoundError on 2026-11-25)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}-{threading.get_ident()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)
