"""Local data directory and the master copy (the bucket): the same setup online and on a laptop (Allen 2026-11-22).

There is only one copy of the data, and the master is in the bucket (config QUANTLAB_DATA_ORIGIN, e.g.
gs://quantlab-data-703253475033). The online service and a laptop
are the same: QUANTLAB_DATA is a directory on the local disk, used as a cache of the master.

    ensure_fresh(settings)      call before opening data: if the master has a new version, fetch the new manifest and
                                switch to it. Data files are not downloaded here; Store downloads a file only when it
                                reads that table (that partition). If the master was asked within FRESH_SECONDS it is
                                not asked again.
    writing                     a data directory with a master is read-only by default. Writing needs the pipeline's
                                lock: writing(settings); the daily pipeline holds the lock itself and uses
                                Store(root, writable=True). On commit Store pushes the master itself (store.py).
    rollback(settings, version) point the master's CURRENT back at an old version (holding the lock).
    upload(settings, path)      send files made locally that the manifest does not manage (runs/<run>/,
                                models/<version>/) to the master.
    local_file / local_dir      the reverse: things under runs/ and models/ that are not local are downloaded from the
                                master (the console viewing backtests, the online service reading model files).
    fresh_file                  a small file that changes in place (results/<id>/index.json): downloaded again on every call.

Where no master is configured (tests, fake data) none of this is done, and the data directory is an ordinary local
directory. The master can also be written as a directory path (for tests).

**Read-only master** (2026-11-25): a machine whose master is configured as the address of the online service
(https://..., the read-only data entry /files) can only read.
writing and rollback refuse outright; upload sends only runs/ (write-once, PUT /files/runs/...), everything else stays
on the machine. Teammates' machines are all
configured this way and cannot change the online data.
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from quantlab.core.errors import QuantLabError, StoreReadOnly

from . import store as store_mod
from . import sync

MARK = store_mod.MARK              # marker file in the data directory: its content is the address of the master
STAMP = ".synced"                  # time of the last ask to the master (the file's modification time)
# asking the master is just reading a small file; after the online pipeline commits, the console sees it within a minute
FRESH_SECONDS = 60


def _err(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def enabled(settings) -> bool:
    """Whether this machine's data directory has a master."""
    return bool(getattr(settings, "data_origin", None))


def read_only(settings) -> bool:
    """Whether this machine's master is a read-only data entry."""
    return enabled(settings) and sync.read_only(settings.data_origin)


def _refuse_write(settings, what: str) -> None:
    if read_only(settings):
        raise StoreReadOnly(f"Local data is a read-only copy of {settings.data_origin}, cannot {what}: only the online service writes "
                            "the source of truth (merge the code to main and it runs in the cloud)")


def ensure_fresh(settings, force: bool = False, log=_err) -> str | None:
    """Make the local CURRENT agree with the master, and return the local version now (returns None if no master is
    configured, and does nothing).
    All manifests the master has and the local does not are fetched (data checks look at the last few manifests, and the
    console lists versions).
    If the master cannot be reached: print a one-line warning and carry on with the version already local."""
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
            sync._put(current, latest.encode())                  # switch only when all manifests are there
            log(f"Data: synced with {origin} to {latest} ({got} new manifests; data files download when used)")
            local = latest
        stamp.touch()
    except Exception as e:  # noqa: BLE001 -- offline, not logged in to gcloud: don't block work, say which version is in use
        log(f"Data: could not reach the source of truth {origin} ({type(e).__name__}: {str(e)[:120]}), using local version {local or '(none yet)'}")
    return local


def _manifests(remote, root: Path) -> int:
    """Fetch the manifests the master has and the local does not. Returns how many were fetched."""
    have = {p.name for p in (root / "manifests").glob("*.json")} if (root / "manifests").exists() else set()
    got = 0
    for rel in remote.names("manifests/"):
        if rel.endswith(".json") and Path(rel).name not in have:
            sync._put(root / rel, remote.read(rel))
            got += 1
    return got


@contextmanager
def writing(settings, connect=None):
    """Write tables into the master holding the pipeline's lock: first align with the master; a Store opened in the
    block can begin / commit, and commit pushes to the master.
    No master configured: does nothing (it is an ordinary local write). If the lock cannot be taken it raises an error
    and does not force the write.
    connect: () -> a context manager for a database connection, connecting per settings by default; tests pass their
    own."""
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
    """Point the master's CURRENT back at an old version (holding the lock), then align the local one. The files are all
    still there, so only the pointer changes."""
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
    from quantlab.core import db  # lazy: loads psycopg
    from quantlab.jobs.daily import PIPELINE_LOCK  # writing the data store and the daily pipeline use the same lock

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
    """A file under the data directory root (e.g. models/short_v1/model.json.gz). If it is not local and there is a
    master: download it first.
    If the master does not have it either: return the local path, and the caller reports "file not found"."""
    path = Path(root) / rel
    remote = None if path.exists() else _origin_of(root)
    if remote is not None:
        try:
            sync._put(path, remote.read(rel))
        except FileNotFoundError:
            pass
    return path


def fresh_file(root: str | Path, rel: str) -> Path:
    """Like local_file, but for a small file that changes in place (results/<id>/index.json): with a master, download it
    again on every call. If the master cannot be reached, keep the local copy."""
    path = Path(root) / rel
    remote = _origin_of(root)
    if remote is not None:
        try:
            sync._put(path, remote.read(rel))
        except FileNotFoundError:
            pass
        except Exception as e:  # noqa: BLE001 -- the master is unreachable: the local copy (maybe stale) is better than nothing
            _err(f"could not refresh {rel} from the master: {type(e).__name__}: {e}")
    return path


def local_dir(root: str | Path, rel: str) -> Path:
    """A directory under the data directory root (e.g. runs/<run>/). If there is a master and it has not been downloaded
    yet: download all files under it.
    After downloading, put a .fetched file so the master is not asked again (a run directory never changes once it has
    been sent to the master)."""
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
    """Send a file or directory under the data directory to the master (same relative path). Returns how many files were
    sent. Returns 0 if no master is configured.
    Only for things like runs/, models/, results/, paper/ that are "made locally and not in the manifest"; table data is pushed
    by Store on commit."""
    if not enabled(settings):
        return 0
    root, path = Path(settings.data_root).absolute(), Path(path).absolute()
    rel = path.relative_to(root)
    if read_only(settings) and rel.parts[0] != "runs":
        log(f"Data: {rel} stays local (the source of truth {settings.data_origin} is a read-only endpoint, nothing is uploaded)")
        return 0
    if rel.parts[0] not in ("runs", "models", "results", "paper"):
        raise QuantLabError(f"{rel} cannot be uploaded this way: only files under runs/, models/, results/ and paper/ can")
    remote = sync.remote_of(settings.data_origin)
    files = [path] if path.is_file() else sorted(f for f in path.rglob("*") if f.is_file())
    if rel.parts[0] == "runs":
        # models a strategy trained during a backtest (objects/models/**/*.pkl) stay on the laptop; their .json descriptions go up
        from quantlab.engine.training import is_local_only  # lazy: loads pandas
        local = [f for f in files if is_local_only(f.relative_to(root).parts)]
        if local:
            files = [f for f in files if f not in set(local)]
            log(f"Data: {len(local)} model files of {rel} stay local (objects/models/*.pkl)")
    if read_only(settings):
        # a laptop with the read-only endpoint: a run directory goes through PUT /files (quantlab/api/files.py), write-once, a few at a time
        kept: list[str] = []

        def put(f: Path) -> None:
            try:
                remote.write(f.relative_to(root).as_posix(), f.read_bytes(), overwrite=False)
            except FileExistsError:
                kept.append(f.name)
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(put, files))
        extra = f"; {len(kept)} already there with other content, the first copy kept: {', '.join(kept[:3])}" if kept else ""
        log(f"Data: uploaded {rel} through {settings.data_origin} ({len(files) - len(kept)} files{extra})")
        return len(files) - len(kept)
    for f in files:
        # model files and the strategies' daily results are never changed once written: if the bucket already has one
        # with different content, raise an error and do not overwrite (except the index.json files of results/ and paper/;
        # a paper account's day files are written once, like results)
        name = f.relative_to(root).as_posix()
        keep = rel.parts[0] == "models" or (rel.parts[0] in ("results", "paper") and f.name != "index.json")
        remote.write(name, f.read_bytes(), overwrite=not keep)
    log(f"Data: uploaded {rel} to {settings.data_origin} ({len(files)} files)")
    return len(files)
