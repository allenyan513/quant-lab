"""The local data directory and the master copy (quantlab/data/mirror.py, and the master-copy part of store.py). The master copy is a directory standing in for the bucket;
GcsRemote (quantlab/cloud/gcs.py) is tested with a fake storage client for conditional writes."""
import io
import os
import shutil
import time
from datetime import date
from pathlib import Path

import pytest
from google.api_core.exceptions import PreconditionFailed

from quantlab.cloud import gcs
from quantlab.core.errors import QuantLabError, StoreConflict, StoreReadOnly
from quantlab.core.settings import Settings
from quantlab.data import mirror, sync
from quantlab.data.portal import DataPortal
from quantlab.data.schemas import FEATURE_BASE, TABLES
from quantlab.data.store import Store, Txn


@pytest.fixture
def origin(store, tmp_path):
    """The master copy: a copy of the fake data directory."""
    root = tmp_path / "origin"
    shutil.copytree(store.root, root)
    return root


def _settings(tmp_path, origin, **kw):
    return Settings(data_root=tmp_path / "local", mode="cloud", data_origin=str(origin), code_version="t", **kw)


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for layer in ("core", "features") for p in (root / layer).rglob("*.parquet")}


def test_the_marker_follows_the_mode(tmp_path, origin, capsys):
    """The MIRROR file only mirrors QUANTLAB_MODE (2026-12-17). A laptop switched back to local mode loses a leftover
    marker, so Store writes again instead of calling the directory a read-only copy; the cloud service marks a fresh
    instance as it starts, before a request reads a file only the bucket has."""
    s = _settings(tmp_path, origin)
    shutil.copytree(origin, s.data_root)
    (s.data_root / mirror.MARK).write_text("https://api-quant-lab.example\n")      # an old setup's address
    mirror.mark(s)
    assert (s.data_root / mirror.MARK).read_text().strip() == str(origin)            # cloud: the master named by the settings
    assert Store(s.data_root).origin == str(origin)

    local = Settings(data_root=s.data_root, code_version="t")
    assert mirror.ensure_fresh(local) is None and not (s.data_root / mirror.MARK).exists()
    assert "QUANTLAB_MODE is local" in capsys.readouterr().err
    Store(s.data_root).begin("own data").abort()                                     # writable: no StoreReadOnly

    from quantlab.cloud.app import create_app
    fresh = _settings(tmp_path / "instance", origin)
    create_app(fresh)
    assert (fresh.data_root / mirror.MARK).read_text().strip() == str(origin)


def test_sync_brings_manifests_not_data_then_only_asks_when_stale(tmp_path, origin):
    s, said = _settings(tmp_path, origin), []
    v = mirror.ensure_fresh(s, log=said.append)
    assert v == Store(origin).version == Store(s.data_root).version and "synced with" in said[0]
    assert (s.data_root / mirror.MARK).exists() and not (origin / mirror.MARK).exists()    # the marker exists only locally, not in the master copy
    assert _files(s.data_root) == set()                                                    # no data file downloaded yet
    assert {p.name for p in (s.data_root / "manifests").iterdir()} == {p.name for p in (origin / "manifests").iterdir()}

    txn = Store(origin).begin("daily update on the master copy")                                           # the master copy has a new version
    txn.write("calendar", Store(origin).read("calendar"), replace_table=True)
    newer = txn.commit()
    assert mirror.ensure_fresh(s, log=said.append) == v and len(said) == 1                 # just asked: do not ask the master copy
    old = time.time() - mirror.FRESH_SECONDS - 5
    os.utime(s.data_root / mirror.STAMP, (old, old))
    assert mirror.ensure_fresh(s, log=said.append) == newer == Store(s.data_root).version
    assert mirror.ensure_fresh(s, force=True, log=said.append) == newer and len(said) == 2  # already in sync: say nothing


def test_reading_downloads_only_what_it_touches(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root)
    assert len(DataPortal(local).sessions()) == len(DataPortal(Store(origin)).sessions())  # reading calendar: download it
    assert _files(s.data_root) == {e["path"] for e in local.manifest["tables"]["calendar"]["partitions"].values()}
    years = local.partitions("features")
    assert len(years) > 1
    day = local.read("features", ["date"], partitions=[years[-1]])["date"].max().date()
    f = DataPortal(local).features(on=day, grid="M", only_universe=False)                 # download only that year's features table
    assert len(f) == len(DataPortal(Store(origin)).features(on=day, grid="M", only_universe=False)) > 0
    got = {p for p in _files(s.data_root) if p.startswith("features/")}
    assert got == {local.manifest["tables"]["features"]["partitions"][years[-1]]["path"]}


def test_reading_a_year_with_no_data_downloads_nothing(tmp_path, origin):
    """#369: a partition that does not exist used to build the whole table's view, which downloads every year."""
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root)
    last = local.partitions("features")[-1]
    feature = next(c for c in Store(origin).read("features", partitions=[last]).columns if c not in FEATURE_BASE)
    later = str(int(last) + 1)
    got = local.read("features", ["date", feature], partitions=[later])
    assert got.empty and list(got.columns) == ["date", feature] and got[feature].dtype == "float64"
    assert local.read("features", partitions=[later]).columns.tolist() == list(TABLES["features"].columns)
    f = DataPortal(local).features([feature], on=date(int(later), 6, 1), grid="M")
    assert f.empty and feature in f.columns                                  # no data that year: empty, not "no such feature"
    assert not {p for p in _files(s.data_root) if p.startswith("features/")}  # (the portal reads the calendar, nothing else)
    with pytest.raises(KeyError, match="not in the features table"):          # a year with data still catches a typo
        DataPortal(local).features([feature + "_typo"], on=date(int(last), 6, 1), grid="M")


def test_offline_keeps_the_local_version(tmp_path, origin):
    s, said = _settings(tmp_path, origin), []
    v = mirror.ensure_fresh(s, log=said.append)
    gone = _settings(tmp_path, tmp_path / "no-such-origin")
    assert mirror.ensure_fresh(gone, force=True, log=said.append) == v
    assert "could not reach the source of truth" in said[-1] and v in said[-1]


def test_no_origin_means_a_plain_local_directory(tmp_path):
    s = Settings(data_root=tmp_path / "a")
    assert mirror.ensure_fresh(s) is None and not (tmp_path / "a").exists()
    assert mirror.upload(s, tmp_path / "a" / "runs") == 0
    with mirror.writing(s):                                                                # no master copy: do nothing
        pass


def test_read_only_unless_writing_or_writable(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root)
    with pytest.raises(StoreReadOnly, match="normally read-only"):
        local.begin("local wants to write")
    with pytest.raises(StoreReadOnly, match="ql admin job rollback"):
        Store.rollback(s.data_root, local.version)
    Store(s.data_root, writable=True).begin("pipeline: holds the lock itself").abort()
    Store(origin).begin("master copy is writable as usual").abort()


def test_commit_pushes_files_then_swaps_the_origin(tmp_path, origin):
    """How the daily pipeline writes: write locally, push to the master copy on commit. After pushing, the master copy and the local one are the same version, and the master copy has the new files and the new manifest."""
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root, writable=True)
    txn = local.begin("pipeline: change one day")
    cal = local.read("calendar")
    txn.write("calendar", cal.iloc[:-1], replace_table=True)
    txn.raw("test/endpoint", [{"a": 1}])
    version = txn.commit()
    assert (origin / "CURRENT").read_text().strip() == version == (s.data_root / "CURRENT").read_text().strip()
    assert (origin / "manifests" / f"{version}.json").exists()
    assert Store(origin).read("calendar").shape[0] == len(cal) - 1                         # the master copy itself can read the new data
    assert list((origin / "raw" / "fmp" / "test" / "endpoint").glob("*.jsonl.gz"))


def test_commit_refuses_when_the_origin_moved(tmp_path, origin):
    """Someone else committed first: the master copy's CURRENT is not this run's parent version. StoreConflict, and neither the master copy's nor the local CURRENT moves."""
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root, writable=True)
    other = Store(origin).begin("someone else")
    other.write("calendar", Store(origin).read("calendar"), replace_table=True)
    theirs = other.commit()
    txn = local.begin("me")
    txn.write("calendar", local.read("calendar").iloc[:-1], replace_table=True)
    with pytest.raises(StoreConflict):
        txn.commit()
    assert (origin / "CURRENT").read_text().strip() == theirs
    assert (s.data_root / "CURRENT").read_text().strip() == local.version


def test_commit_succeeds_when_a_sync_copied_it_down_first(tmp_path, origin, monkeypatch):
    """#369: between the master swap and the local one, a console request's ensure_fresh (no lock) can move the local
    CURRENT to the version just committed. That is the commit succeeding, not a conflict."""
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root, writable=True)
    push = Txn._push

    def push_then_sync(self, manifest):
        push(self, manifest)
        mirror.ensure_fresh(s, force=True, log=lambda *_: None)
    monkeypatch.setattr(Txn, "_push", push_then_sync)
    txn = local.begin("pipeline")
    txn.write("calendar", local.read("calendar").iloc[:-1], replace_table=True)
    version = txn.commit()
    assert (origin / "CURRENT").read_text().strip() == version == (s.data_root / "CURRENT").read_text().strip()


def test_writing_under_the_pipeline_lock(tmp_path, origin):
    """The local machine writes to the master copy (ql admin features push): takes the pipeline lock; if the lock is held it errors out and does not force a write."""
    from quantlab.data import lock
    from quantlab.features.api import build_features, merge_existing, write_features
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    before = Store(origin).version
    with mirror.writing(s):
        local = Store(s.data_root)
        df = build_features(DataPortal(local), [date(2024, 6, 3)], grid="D", names=["roic"])
        version = write_features(local, merge_existing(DataPortal(local), df), note="research: add one day")
    assert Store(origin).version == Store(s.data_root).version == version != before
    a = Store(origin).read("features", where="date = '2024-06-03' and grid = 'D'")
    b = Store(s.data_root).read("features", where="date = '2024-06-03' and grid = 'D'")
    assert len(a) == len(b) > 0
    with pytest.raises(StoreReadOnly):                                                     # outside writing: read only again
        Store(s.data_root).begin()
    other = _settings(tmp_path / "other", origin)                                          # another machine on the same master
    with lock.held(other) as got:
        assert got
        with pytest.raises(QuantLabError, match="write lock is taken"), mirror.writing(s):
            pass
    assert Store(origin).version == version


def test_rollback_moves_the_origin(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    first = Store(origin).version
    txn = Store(s.data_root, writable=True).begin("new version")
    txn.write("calendar", Store(s.data_root).read("calendar").iloc[:-1], replace_table=True)
    txn.commit()
    mirror.rollback(s, first)
    assert (origin / "CURRENT").read_text().strip() == first == Store(s.data_root).version
    with pytest.raises(QuantLabError, match="has no version"):
        mirror.rollback(s, "no-such-version")


def test_runs_and_models_come_down_when_needed(tmp_path, origin):
    run = origin / "runs" / "20261122T000000-abcdef"
    (run / "grades").mkdir(parents=True)
    (run / "run.json").write_text("{}")
    (run / "grades" / "2024-01-02.json").write_text("[]")
    (origin / "models" / "m1").mkdir(parents=True)
    (origin / "models" / "m1" / "model.json.gz").write_bytes(b"tree")
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    assert mirror.local_file(s.data_root, "runs/20261122T000000-abcdef/run.json").read_text() == "{}"
    assert not (s.data_root / "runs" / run.name / "grades").exists()                      # download only the one needed
    d = mirror.local_dir(s.data_root, f"runs/{run.name}")
    assert (d / "grades" / "2024-01-02.json").read_text() == "[]" and (d / ".fetched").exists()
    assert mirror.local_file(s.data_root, "models/m1/model.json.gz").read_bytes() == b"tree"
    assert not mirror.local_file(s.data_root, "models/missing/model.json.gz").exists()


def test_result_index_is_read_fresh_and_day_files_once(tmp_path, origin):
    """results/<id>/index.json changes daily: read again from the master every time (outputs.read_index); a day's file never
    changes: downloaded once (outputs.exists / outputs.read)."""
    import json
    from datetime import date

    from quantlab.live import outputs
    d = origin / "results" / "long_12m"
    d.mkdir(parents=True)
    (d / "index.json").write_text(json.dumps({"strategy": "long_12m", "days": ["2025-01-02"], "latest": "2025-01-02"}))
    (d / "2025-01-02.json").write_text('{"as_of": "2025-01-02"}')
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    assert outputs.read_index(s.data_root, "long_12m")["latest"] == "2025-01-02"
    assert outputs.exists(s.data_root, "long_12m", date(2025, 1, 2))
    assert not outputs.exists(s.data_root, "long_12m", date(2025, 1, 3))
    (d / "index.json").write_text(json.dumps({"strategy": "long_12m", "days": ["2025-01-02", "2025-01-03"], "latest": "2025-01-03"}))
    assert outputs.read_index(s.data_root, "long_12m")["latest"] == "2025-01-03"         # not the stale local copy
    assert outputs.read_index(s.data_root, "short_7d") is None


def test_upload_runs_and_models(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    run = s.data_root / "runs" / "20261122T000000-abcdef"
    (run / "sub").mkdir(parents=True)
    (run / "run.json").write_text("{}")
    (run / "sub" / "x.txt").write_text("content")
    assert mirror.upload(s, run, log=lambda *_: None) == 2
    assert (origin / "runs" / run.name / "sub" / "x.txt").read_text() == "content"
    with pytest.raises(QuantLabError, match="only files under runs/, models/, results/ and paper/"):
        mirror.upload(s, s.data_root / "core")
    model = s.data_root / "models" / "m1" / "model.json.gz"                               # model file: once written it is not changed
    model.parent.mkdir(parents=True)
    model.write_bytes(b"one")
    assert mirror.upload(s, model.parent, log=lambda *_: None) == 1
    assert mirror.upload(s, model.parent, log=lambda *_: None) == 1                       # same content: can be uploaded again
    model.write_bytes(b"two")
    with pytest.raises(FileExistsError, match="written files never change"):
        mirror.upload(s, model.parent, log=lambda *_: None)
    assert (origin / "models" / "m1" / "model.json.gz").read_bytes() == b"one"


def test_trained_models_in_a_run_stay_local(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    run = s.data_root / "runs" / "20261202T000000-abcdef"
    models = run / "objects" / "models" / "lgbm"
    models.mkdir(parents=True)
    (run / "run.json").write_text("{}")
    (models / "2020-01-02.pkl").write_bytes(b"model")
    (models / "2020-01-02.json").write_text("{}")
    said = []
    assert mirror.upload(s, run, log=said.append) == 2
    assert (origin / "runs" / run.name / "objects" / "models" / "lgbm" / "2020-01-02.json").is_file()
    assert not (origin / "runs" / run.name / "objects" / "models" / "lgbm" / "2020-01-02.pkl").exists()
    assert any("stay local" in m for m in said)


def test_study_uploads_its_run_dir(tmp_path, origin):
    from quantlab.research import experiments as E
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    with E.study("short_ml_signal", {"a": 1}, store=Store(s.data_root), settings=s) as run:
        run.summary = {"main": 1.0}
    assert (origin / "runs" / run.run_id / "run.json").exists()


# -- Bucket: conditional writes tested with a fake storage client --

class FakeBlob:
    def __init__(self, bucket, name):
        self.bucket, self.name, self.chunk_size = bucket, name, None

    @property
    def generation(self):
        return self.bucket.generations.get(self.name)

    def upload_from_string(self, data, if_generation_match=None, timeout=None):
        current = self.bucket.generations.get(self.name, 0)
        if if_generation_match is not None and current != if_generation_match:
            raise PreconditionFailed(f"{self.name}: generation {current} != {if_generation_match}")
        self.bucket.objects[self.name] = data if isinstance(data, bytes) else data.encode()
        self.bucket.generations[self.name] = current + 1

    def download_as_bytes(self, if_generation_match=None):
        if if_generation_match is not None and self.generation != if_generation_match:
            raise PreconditionFailed(self.name)
        return self.bucket.objects[self.name]

    def open(self, mode="rb", chunk_size=None):
        assert mode == "rb"
        return io.BytesIO(self.bucket.objects[self.name])


class FakeBucket:
    def __init__(self):
        self.objects, self.generations = {}, {}

    def blob(self, name):
        return FakeBlob(self, name)

    def get_blob(self, name):
        return FakeBlob(self, name) if name in self.objects else None

    def list_blobs(self, prefix=""):
        return [FakeBlob(self, n) for n in sorted(self.objects) if n.startswith(prefix)]


def test_gcs_remote_writes_lists_and_swaps():
    bucket = FakeBucket()
    r = gcs.GcsRemote("gs://b/prod", bucket=bucket)
    r.write("manifests/v1.json", b"{}", overwrite=False)
    r.write("manifests/v1.json", b"{}", overwrite=False)                                  # same content: left alone
    with pytest.raises(FileExistsError):
        r.write("manifests/v1.json", b"{changed}", overwrite=False)
    r.write("CURRENT", b"v1")
    assert r.names("manifests/") == ["manifests/v1.json"] and bucket.objects["prod/CURRENT"] == b"v1"
    r.swap("CURRENT", b"v2", expect="v1")
    assert r.read("CURRENT") == b"v2"
    with pytest.raises(StoreConflict, match="source of truth CURRENT is now v2"):
        r.swap("CURRENT", b"v3", expect="v1")
    with pytest.raises(FileNotFoundError):
        r.read("missing")
    big = b"x" * (sync.CHUNK + 1)
    r.write("core/big.parquet", big, overwrite=False)
    assert bucket.objects["prod/core/big.parquet"] == big


def test_parallel_downloads_of_the_same_file_do_not_collide(tmp_path, monkeypatch):
    """Several requests in the service read the same not-yet-downloaded file at once: each writes its own temp file, all succeed, and the content is complete."""
    import threading

    from quantlab.data import sync
    data = b"x" * 1_000_000
    start = threading.Barrier(8)
    real_replace, errors = os.replace, []

    def slow_replace(a, b):                   # let everyone finish writing the temp file and then rename together, widening the collision window
        start.wait(timeout=5)
        real_replace(a, b)

    monkeypatch.setattr(sync.os, "replace", slow_replace)

    def put():
        try:
            sync._put(tmp_path / "core" / "t" / "f.parquet", data)
        except Exception as e:               # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=put) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and (tmp_path / "core" / "t" / "f.parquet").read_bytes() == data
    assert [p.name for p in (tmp_path / "core" / "t").iterdir()] == ["f.parquet"]      # no temp file left behind


def test_gcs_remote_streams_in_chunks(monkeypatch):
    """The results entry (/files) reads from the bucket chunk by chunk, not loading everything into memory."""
    monkeypatch.setattr(sync, "CHUNK", 4)
    bucket = FakeBucket()
    r = gcs.GcsRemote("gs://b/prod", bucket=bucket)
    r.write("core/a.parquet", b"0123456789")
    assert list(r.stream("core/a.parquet")) == [b"0123", b"4567", b"89"]
    with pytest.raises(FileNotFoundError):
        next(r.stream("core/missing.parquet"))


def test_pipeline_lock_on_a_bucket(tmp_path, monkeypatch):
    """The lock object in a bucket: created only if absent, so a second taker loses; released by swapping in "free"."""
    from quantlab.data import lock
    bucket = FakeBucket()
    remote = gcs.GcsRemote("gs://b/data", bucket=bucket)
    monkeypatch.setattr(sync, "remote_of", lambda spec: remote)
    a = Settings(data_root=tmp_path / "a", mode="cloud", data_origin="gs://b/data", code_version="t")
    b = Settings(data_root=tmp_path / "b", mode="cloud", data_origin="gs://b/data", code_version="t")
    with lock.held(a) as got_a:
        assert got_a and b"owner" in bucket.objects["data/locks/pipeline"]
        with lock.held(b) as got_b:
            assert not got_b
    assert bucket.objects["data/locks/pipeline"] == b"free"
    with lock.held(b) as got_b:
        assert got_b
