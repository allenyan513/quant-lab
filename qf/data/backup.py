"""Backups of qf's store (data/qf/): a local snapshot, and a copy in Cloudflare R2.

    1. SNAPSHOT  data/qf_backup/<through>_<version>/ - an APFS clone (cp -c):
                 instant, and it takes no space until the update rewrites a
                 file. Modification times are kept, so store.version() is the
                 same. `qf data update` takes one before it writes; the newest
                 KEEP stay.
    2. UPLOAD    each file of a snapshot to r2://<bucket>/qf/<name>/, then
                 backup.json (sizes, sha256, mtimes, version) LAST: a snapshot
                 without it is incomplete. The request carries the file's
                 sha256, so R2 refuses a body that arrived damaged. Never
                 deletes anything remote (old snapshots: an R2 lifecycle rule).
    3. RESTORE   downloads a snapshot into a NEW directory, checks every
                 sha256, puts the mtimes back and checks store.version() -
                 data/qf/ itself is never overwritten.
    4. SECRECY   R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY come
                 from .env (R2_BUCKET too, default quant-lab) and are never
                 printed. Requests are signed with AWS Signature V4 by hand,
                 like fmp.py's client: no boto3.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import subprocess
from contextlib import contextmanager
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from qf import paths
from qf.data.store import DataStore

SNAPSHOTS = paths.DATA / "qf_backup"
RESTORES = paths.DATA / "qf_restore"
KEEP = 10                                    # local snapshots kept (one a trading day: two weeks)
PREFIX = "qf/"
MARKER = "backup.json"
RETRIES = 4
CHUNK = 8 * 1024 ** 2
EMPTY_SHA = hashlib.sha256(b"").hexdigest()
S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


def log(msg: str) -> None:
    print(f"[backup {datetime.now():%H:%M:%S}] {msg}", flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
    return h.hexdigest()


# -- 1. local snapshot ----------------------------------------------------------
def snapshot_name(store: DataStore) -> str:
    """<last session>_<version>: what the data covers, and exactly which data."""
    through = pd.Timestamp(store.read("calendar", columns=["date"])["date"].max())
    return f"{through:%Y-%m-%d}_{store.version()}"


def snapshot(store: DataStore | None = None, root: Path = SNAPSHOTS, keep: int = KEEP) -> Path:
    """Clone the store into root/<name>/ (a no-op if that snapshot exists)."""
    store = store or DataStore()
    if not store.exists("calendar"):
        raise SystemExit(f"no qf store in {store.root}")
    dst = root / snapshot_name(store)
    if dst.exists():
        log(f"snapshot exists: {dst}")
        return dst
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f".{dst.name}.partial"
    clone(store.root, tmp)
    if DataStore(tmp).version() != store.version():
        shutil.rmtree(tmp)
        raise RuntimeError("the snapshot's version differs from the store's - was the store being written?")
    tmp.rename(dst)
    log(f"snapshot: {dst}")
    for old in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))[:-keep]:
        shutil.rmtree(old)
        log(f"removed old snapshot: {old.name}")
    return dst


def clone(src: Path, dst: Path) -> None:
    """dst = a copy of src: an APFS clone (copy-on-write, instant, keeps
    mtimes - so the copy has the same version()), else a plain copy."""
    shutil.rmtree(dst, ignore_errors=True)
    try:
        subprocess.run(["cp", "-cRp", str(src), str(dst)], check=True, capture_output=True)
    except (subprocess.CalledProcessError, FileNotFoundError):
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst, copy_function=shutil.copy2)
    for junk in dst.glob("*.tmp"):   # a write that was cut off
        junk.unlink()


@contextmanager
def staged(store: DataStore | None = None):
    """A clone of the store to write into, swapped in whole when the block
    ends and thrown away if it raises - so nobody reading data/qf/ ever sees
    half an update (prices new, earnings old), and a failed update leaves the
    store exactly as it was.

        with staged() as s:
            update(store=s)
    """
    store = store or DataStore()
    root = store.root.resolve()
    stage, prev = root.with_name(f".{root.name}.staging"), root.with_name(f".{root.name}.previous")
    clone(root, stage)
    try:
        yield DataStore(stage)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    shutil.rmtree(prev, ignore_errors=True)
    root.rename(prev)              # two renames: data/qf/ is missing for microseconds, never mixed
    stage.rename(root)
    shutil.rmtree(prev, ignore_errors=True)    # a reader still holding old files keeps them until it closes them


# -- the R2 client ----------------------------------------------------------------
def _env(path: Path = paths.ROOT / ".env") -> dict[str, str]:
    env = {}
    for line in path.read_text().splitlines() if path.exists() else []:
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("\"'")
    missing = [k for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY") if not env.get(k)]
    if missing:
        raise SystemExit(f"{', '.join(missing)} missing from {path}")
    return env


def _quote(s: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(s, safe=safe)


def sign(method: str, host: str, path: str, query: dict, headers: dict, payload_sha: str,
         key_id: str, secret: str, now: datetime, region: str = "auto", service: str = "s3") -> str:
    """The Authorization header of AWS Signature V4. `headers` are all signed
    and must include host and x-amz-date."""
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    names = sorted(k.lower() for k in headers)
    vals = {k.lower(): " ".join(str(v).split()) for k, v in headers.items()}
    canonical = "\n".join([
        method,
        _quote(path, safe="-_.~/"),
        "&".join(f"{_quote(k)}={_quote(str(v))}" for k, v in sorted(query.items())),
        "".join(f"{n}:{vals[n]}\n" for n in names),
        ";".join(names),
        payload_sha,
    ])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = f"AWS4{secret}".encode()
    for part in (day, region, service, "aws4_request"):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={';'.join(names)}, Signature={sig}"


class R2:
    """put / head / get / list on one bucket - all a backup needs."""

    def __init__(self, env: dict[str, str] | None = None) -> None:
        env = env or _env()
        self.host = f"{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com"
        self.bucket = env.get("R2_BUCKET") or "quant-lab"
        self._id, self._secret = env["R2_ACCESS_KEY_ID"], env["R2_SECRET_ACCESS_KEY"]

    def _open(self, method: str, key: str = "", query: dict | None = None,
              body: Path | bytes | None = None, payload_sha: str = EMPTY_SHA):
        query = query or {}
        path = f"/{self.bucket}" + (f"/{key}" if key else "")
        size = (body.stat().st_size if isinstance(body, Path) else len(body)) if body is not None else 0
        for attempt in range(RETRIES):
            now = datetime.now(timezone.utc)
            headers = {"host": self.host, "x-amz-date": now.strftime("%Y%m%dT%H%M%SZ"),
                       "x-amz-content-sha256": payload_sha}
            auth = sign(method, self.host, path, query, headers, payload_sha, self._id, self._secret, now)
            qs = "&".join(f"{_quote(k)}={_quote(str(v))}" for k, v in sorted(query.items()))
            url = f"https://{self.host}{_quote(path, safe='-_.~/')}" + (f"?{qs}" if qs else "")
            f = open(body, "rb") if isinstance(body, Path) else None
            try:
                req = urllib.request.Request(url, data=f if f else body, method=method,
                                             headers={**headers, "Authorization": auth,
                                                      **({"Content-Length": str(size)} if body is not None else {})})
                return urllib.request.urlopen(req, timeout=600)
            except urllib.error.HTTPError as e:
                if e.code >= 500 or e.code == 429:
                    time.sleep(5 * 2 ** attempt)
                    continue
                if e.code == 404:
                    return None
                raise RuntimeError(f"R2 {method} {key or self.bucket}: HTTP {e.code} {e.read()[:300]!r}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                time.sleep(5 * 2 ** attempt)
            finally:
                if f:
                    f.close()
        raise RuntimeError(f"R2 {method} {key or self.bucket} failed {RETRIES} times")

    def put(self, key: str, body: Path | bytes, sha: str) -> None:
        r = self._open("PUT", key, body=body, payload_sha=sha)
        if r is None:
            raise RuntimeError(f"R2 PUT {key}: bucket {self.bucket!r} not found")
        r.close()

    def head(self, key: str) -> int | None:
        """The object's size, None if it is not there."""
        r = self._open("HEAD", key)
        if r is None:
            return None
        r.close()
        return int(r.headers["Content-Length"])

    def get(self, key: str, dest: Path) -> str:
        """Stream the object to dest; returns its sha256."""
        r = self._open("GET", key)
        if r is None:
            raise FileNotFoundError(f"r2://{self.bucket}/{key}")
        h = hashlib.sha256()
        with r, open(dest, "wb") as f:
            while block := r.read(CHUNK):
                h.update(block)
                f.write(block)
        return h.hexdigest()

    def list(self, prefix: str) -> list[str]:
        """The 'folders' right under prefix."""
        out, token = [], None
        while True:
            q = {"list-type": "2", "prefix": prefix, "delimiter": "/", **({"continuation-token": token} if token else {})}
            r = self._open("GET", query=q)
            if r is None:
                raise RuntimeError(f"bucket {self.bucket!r} not found")
            with r:
                xml = ET.fromstring(r.read())
            out += [p.text for p in xml.iter(f"{S3_NS}Prefix") if p.text != prefix]
            token = xml.findtext(f"{S3_NS}NextContinuationToken")
            if not token:
                return out


# -- 2. upload ----------------------------------------------------------------------
def upload(snap: Path, client=None) -> str:
    """Upload a snapshot directory; returns its remote prefix."""
    client = client or R2()
    prefix = f"{PREFIX}{snap.name}/"
    if client.head(prefix + MARKER) is not None:
        log(f"already in R2: {prefix}")
        return prefix
    files = sorted(p for p in snap.iterdir() if p.is_file() and p.suffix != ".tmp")
    record = {"name": snap.name, "version": DataStore(snap).version(),
              "uploaded": datetime.now(timezone.utc).isoformat(timespec="seconds"), "files": {}}
    total = sum(p.stat().st_size for p in files)
    log(f"uploading {len(files)} files, {total / 1024 ** 2:,.0f} MB -> r2://{getattr(client, 'bucket', '?')}/{prefix}")
    for p in files:
        st = p.stat()
        sha = sha256(p)
        client.put(prefix + p.name, p, sha)
        if client.head(prefix + p.name) != st.st_size:
            raise RuntimeError(f"{p.name}: size in R2 differs after upload")
        record["files"][p.name] = {"size": st.st_size, "sha256": sha, "mtime_ns": st.st_mtime_ns}
        log(f"  {p.name} ({st.st_size / 1024 ** 2:,.1f} MB)")
    body = json.dumps(record, indent=2).encode()
    client.put(prefix + MARKER, body, hashlib.sha256(body).hexdigest())
    log(f"done: {prefix} (version {record['version']})")
    return prefix


def backup(store: DataStore | None = None, client=None, local_only: bool = False) -> Path:
    """Snapshot, then upload the snapshot."""
    snap = snapshot(store)
    if not local_only:
        upload(snap, client)
    return snap


# -- 3. list / restore ---------------------------------------------------------------
def remote(client=None) -> list[str]:
    """Names of the snapshots in R2 (complete or not)."""
    client = client or R2()
    return sorted(p[len(PREFIX):].rstrip("/") for p in client.list(PREFIX))


def restore(name: str, to: Path | None = None, client=None) -> Path:
    """Download snapshot `name` into `to` (default data/qf_restore/<name>/) and
    check it. To use it: move data/qf aside and move this in its place."""
    client = client or R2()
    to = Path(to or RESTORES / name)
    if to.exists():
        raise SystemExit(f"{to} exists - restore never overwrites")
    prefix = f"{PREFIX}{name}/"
    tmp = to.parent / f".{to.name}.partial"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        client.get(prefix + MARKER, tmp / MARKER)
    except FileNotFoundError:
        shutil.rmtree(tmp)
        raise SystemExit(f"no complete snapshot {name!r} in R2 (have: {', '.join(remote(client)) or 'none'})") from None
    record = json.loads((tmp / MARKER).read_text())
    (tmp / MARKER).unlink()
    for fname, info in record["files"].items():
        got = client.get(prefix + fname, tmp / fname)
        if got != info["sha256"]:
            raise RuntimeError(f"{fname}: sha256 differs from the backup's record ({tmp} kept)")
        os.utime(tmp / fname, ns=(info["mtime_ns"], info["mtime_ns"]))
        log(f"  {fname} ok")
    version = DataStore(tmp).version()
    if version != record["version"]:
        raise RuntimeError(f"restored version {version} != backed-up {record['version']} ({tmp} kept)")
    tmp.rename(to)
    log(f"restored {name} -> {to} (version {version})")
    return to
