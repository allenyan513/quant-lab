"""本地数据目录和正本（quantlab/data/mirror.py、store.py 里有正本的那部分）。正本用一个目录代替桶；
GcsRemote 用一个假的存储客户端测条件写。"""
import io
import os
import shutil
import time
from datetime import date
from pathlib import Path

import pytest
from google.api_core.exceptions import PreconditionFailed

from quantlab.contracts.errors import QuantLabError, StoreConflict, StoreReadOnly
from quantlab.core.settings import Settings
from quantlab.data import mirror, sync
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store


@pytest.fixture
def origin(store, tmp_path):
    """正本：假数据目录的一份拷贝。"""
    root = tmp_path / "origin"
    shutil.copytree(store.root, root)
    return root


def _settings(tmp_path, origin, **kw):
    return Settings(data_root=tmp_path / "local", data_origin=str(origin), code_version="t", **kw)


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for layer in ("core", "features") for p in (root / layer).rglob("*.parquet")}


def test_sync_brings_manifests_not_data_then_only_asks_when_stale(tmp_path, origin):
    s, said = _settings(tmp_path, origin), []
    v = mirror.ensure_fresh(s, log=said.append)
    assert v == Store(origin).version == Store(s.data_root).version and "synced with" in said[0]
    assert (s.data_root / mirror.MARK).exists() and not (origin / mirror.MARK).exists()    # 标记只在本地，不进正本
    assert _files(s.data_root) == set()                                                    # 数据文件还一个没下
    assert {p.name for p in (s.data_root / "manifests").iterdir()} == {p.name for p in (origin / "manifests").iterdir()}

    txn = Store(origin).begin("正本上的每日更新")                                           # 正本有了新版本
    txn.write("calendar", Store(origin).read("calendar"), replace_table=True)
    newer = txn.commit()
    assert mirror.ensure_fresh(s, log=said.append) == v and len(said) == 1                 # 刚问过：不问正本
    old = time.time() - mirror.FRESH_SECONDS - 5
    os.utime(s.data_root / mirror.STAMP, (old, old))
    assert mirror.ensure_fresh(s, log=said.append) == newer == Store(s.data_root).version
    assert mirror.ensure_fresh(s, force=True, log=said.append) == newer and len(said) == 2  # 已经一致：不出声


def test_reading_downloads_only_what_it_touches(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root)
    assert len(DataPortal(local).sessions()) == len(DataPortal(Store(origin)).sessions())  # 读 calendar：下载它
    assert _files(s.data_root) == {e["path"] for e in local.manifest["tables"]["calendar"]["partitions"].values()}
    years = local.partitions("features")
    assert len(years) > 1
    day = local.read("features", ["date"], partitions=[years[-1]])["date"].max().date()
    f = DataPortal(local).features(on=day, grid="M", only_universe=False)                 # 只下载那一年的因子表
    assert len(f) == len(DataPortal(Store(origin)).features(on=day, grid="M", only_universe=False)) > 0
    got = {p for p in _files(s.data_root) if p.startswith("features/")}
    assert got == {local.manifest["tables"]["features"]["partitions"][years[-1]]["path"]}


def test_offline_keeps_the_local_version(tmp_path, origin):
    s, said = _settings(tmp_path, origin), []
    v = mirror.ensure_fresh(s, log=said.append)
    gone = _settings(tmp_path, tmp_path / "没有这个正本")
    assert mirror.ensure_fresh(gone, force=True, log=said.append) == v
    assert "could not reach the source of truth" in said[-1] and v in said[-1]


def test_no_origin_means_a_plain_local_directory(tmp_path):
    s = Settings(data_root=tmp_path / "a")
    assert mirror.ensure_fresh(s) is None and not (tmp_path / "a").exists()
    assert mirror.upload(s, tmp_path / "a" / "runs") == 0
    with mirror.writing(s):                                                                # 没有正本：什么都不做
        pass


def test_read_only_unless_writing_or_writable(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root)
    with pytest.raises(StoreReadOnly, match="normally read-only"):
        local.begin("本机想写")
    with pytest.raises(StoreReadOnly, match="ql job rollback"):
        Store.rollback(s.data_root, local.version)
    Store(s.data_root, writable=True).begin("流水线：自己拿着锁").abort()
    Store(origin).begin("正本照常能写").abort()


def test_commit_pushes_files_then_swaps_the_origin(tmp_path, origin):
    """每日流水线的写法：本地写、提交时推正本。推完正本和本地是同一个版本，正本里有新文件和新清单。"""
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root, writable=True)
    txn = local.begin("流水线：改一天")
    cal = local.read("calendar")
    txn.write("calendar", cal.iloc[:-1], replace_table=True)
    txn.raw("test/endpoint", [{"a": 1}])
    version = txn.commit()
    assert (origin / "CURRENT").read_text().strip() == version == (s.data_root / "CURRENT").read_text().strip()
    assert (origin / "manifests" / f"{version}.json").exists()
    assert Store(origin).read("calendar").shape[0] == len(cal) - 1                         # 正本自己能读到新数据
    assert list((origin / "raw" / "fmp" / "test" / "endpoint").glob("*.jsonl.gz"))


def test_commit_refuses_when_the_origin_moved(tmp_path, origin):
    """别人先提交了：正本的 CURRENT 不是这次的父版本。StoreConflict，正本和本地的 CURRENT 都不动。"""
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root, writable=True)
    other = Store(origin).begin("别人")
    other.write("calendar", Store(origin).read("calendar"), replace_table=True)
    theirs = other.commit()
    txn = local.begin("我")
    txn.write("calendar", local.read("calendar").iloc[:-1], replace_table=True)
    with pytest.raises(StoreConflict):
        txn.commit()
    assert (origin / "CURRENT").read_text().strip() == theirs
    assert (s.data_root / "CURRENT").read_text().strip() == local.version


def test_writing_under_the_pipeline_lock(tmp_path, origin, connect):
    """本机往正本里写（ql features push）：拿流水线的锁；锁被占着就报错，不硬写。"""
    from quantlab.core.db import advisory_lock
    from quantlab.factors.api import build_features, merge_existing, write_features
    from quantlab.jobs.daily import PIPELINE_LOCK
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    before = Store(origin).version
    with mirror.writing(s, connect):
        local = Store(s.data_root)
        df = build_features(DataPortal(local), [date(2024, 6, 3)], grid="D", names=["roic"])
        version = write_features(local, merge_existing(DataPortal(local), df), note="研究：补一天")
    assert Store(origin).version == Store(s.data_root).version == version != before
    a = Store(origin).read("features", where="date = '2024-06-03' and grid = 'D'")
    b = Store(s.data_root).read("features", where="date = '2024-06-03' and grid = 'D'")
    assert len(a) == len(b) > 0
    with pytest.raises(StoreReadOnly):                                                     # 出了 writing：又是只读
        Store(s.data_root).begin()
    with connect() as other, advisory_lock(other, PIPELINE_LOCK) as got:
        assert got
        with pytest.raises(QuantLabError, match="write lock is taken"), mirror.writing(s, connect):
            pass
    assert Store(origin).version == version


def test_rollback_moves_the_origin(tmp_path, origin, connect):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    first = Store(origin).version
    txn = Store(s.data_root, writable=True).begin("新版本")
    txn.write("calendar", Store(s.data_root).read("calendar").iloc[:-1], replace_table=True)
    txn.commit()
    mirror.rollback(s, first, connect)
    assert (origin / "CURRENT").read_text().strip() == first == Store(s.data_root).version
    with pytest.raises(QuantLabError, match="has no version"):
        mirror.rollback(s, "没有这个版本", connect)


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
    assert not (s.data_root / "runs" / run.name / "grades").exists()                      # 只下载要的那一个
    d = mirror.local_dir(s.data_root, f"runs/{run.name}")
    assert (d / "grades" / "2024-01-02.json").read_text() == "[]" and (d / ".fetched").exists()
    assert mirror.local_file(s.data_root, "models/m1/model.json.gz").read_bytes() == b"tree"
    assert not mirror.local_file(s.data_root, "models/没有/model.json.gz").exists()


def test_upload_runs_and_models(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    run = s.data_root / "runs" / "20261122T000000-abcdef"
    (run / "sub").mkdir(parents=True)
    (run / "run.json").write_text("{}")
    (run / "sub" / "x.txt").write_text("内容")
    assert mirror.upload(s, run, log=lambda *_: None) == 2
    assert (origin / "runs" / run.name / "sub" / "x.txt").read_text() == "内容"
    with pytest.raises(QuantLabError, match="only files under runs/, models/ and results/"):
        mirror.upload(s, s.data_root / "core")
    model = s.data_root / "models" / "m1" / "model.json.gz"                               # 模型文件：写了就不改
    model.parent.mkdir(parents=True)
    model.write_bytes(b"one")
    assert mirror.upload(s, model.parent, log=lambda *_: None) == 1
    assert mirror.upload(s, model.parent, log=lambda *_: None) == 1                       # 同样的内容：可以再传
    model.write_bytes(b"two")
    with pytest.raises(FileExistsError, match="written files never change"):
        mirror.upload(s, model.parent, log=lambda *_: None)
    assert (origin / "models" / "m1" / "model.json.gz").read_bytes() == b"one"


def test_study_uploads_its_run_dir(tmp_path, origin):
    from quantlab.research import experiments as E
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    with E.study("short_ml_signal", {"a": 1}, store=Store(s.data_root), settings=s) as run:
        run.summary = {"main": 1.0}
    assert (origin / "runs" / run.run_id / "run.json").exists()


# —— 桶：用假的存储客户端测条件写 ——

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
    r = sync.GcsRemote("gs://b/prod", bucket=bucket)
    r.write("manifests/v1.json", b"{}", overwrite=False)
    r.write("manifests/v1.json", b"{}", overwrite=False)                                  # 同样的内容：不动
    with pytest.raises(FileExistsError):
        r.write("manifests/v1.json", b"{changed}", overwrite=False)
    r.write("CURRENT", b"v1")
    assert r.names("manifests/") == ["manifests/v1.json"] and bucket.objects["prod/CURRENT"] == b"v1"
    r.swap("CURRENT", b"v2", expect="v1")
    assert r.read("CURRENT") == b"v2"
    with pytest.raises(StoreConflict, match="source of truth CURRENT is now v2"):
        r.swap("CURRENT", b"v3", expect="v1")
    with pytest.raises(FileNotFoundError):
        r.read("没有")
    big = b"x" * (sync.CHUNK + 1)
    r.write("core/big.parquet", big, overwrite=False)
    assert bucket.objects["prod/core/big.parquet"] == big


def test_parallel_downloads_of_the_same_file_do_not_collide(tmp_path, monkeypatch):
    """服务里几个请求同时读到同一个还没下载的文件：各自写各自的临时文件，都成功，内容完整。"""
    import threading

    from quantlab.data import sync
    data = b"x" * 1_000_000
    start = threading.Barrier(8)
    real_replace, errors = os.replace, []

    def slow_replace(a, b):                   # 让大家都写完临时文件、再一起改名，把撞车的窗口撑大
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
    assert [p.name for p in (tmp_path / "core" / "t").iterdir()] == ["f.parquet"]      # 没有留下临时文件


def test_gcs_remote_streams_in_chunks(monkeypatch):
    """线上的数据入口（/files）从桶里一块一块地读，不整个放进内存。"""
    monkeypatch.setattr(sync, "CHUNK", 4)
    bucket = FakeBucket()
    r = sync.GcsRemote("gs://b/prod", bucket=bucket)
    r.write("core/a.parquet", b"0123456789")
    assert list(r.stream("core/a.parquet")) == [b"0123", b"4567", b"89"]
    with pytest.raises(FileNotFoundError):
        next(r.stream("core/没有.parquet"))
