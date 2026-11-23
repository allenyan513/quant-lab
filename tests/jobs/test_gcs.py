"""在挂载的桶上写数据仓库：用一个假的存储客户端。

假桶把对象写到一个本地目录里，这个目录就当作"挂载的桶"：Store 照常从它读。所以除了检查条件写入，
还能跑一遍完整的"开事务 → 写 → 提交 → 再打开"。真实的桶上的验证是手动的，记在 deploy/README.md。
"""
from pathlib import Path

import pandas as pd
import pytest
from google.api_core.exceptions import PreconditionFailed

from quantlab.contracts.errors import StoreConflict
from quantlab.core.settings import Settings
from quantlab.data import store as store_mod
from quantlab.data.store import Store
from quantlab.jobs import gcs


class FakeBlob:
    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name

    @property
    def generation(self):
        return self.bucket.generations.get(self.name)

    def upload_from_string(self, data, if_generation_match=None, timeout=None):
        self.bucket.uploads.append(self.name)
        if self.bucket.before_upload:
            self.bucket.before_upload(self.name)
        current = self.bucket.generations.get(self.name, 0)
        if if_generation_match is not None and current != if_generation_match:
            raise PreconditionFailed(f"{self.name}: generation {current} != {if_generation_match}")
        path = self.bucket.root / self.name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        self.bucket.generations[self.name] = self.bucket.next_generation()

    def download_as_bytes(self, if_generation_match=None):
        if if_generation_match is not None and self.generation != if_generation_match:
            raise PreconditionFailed(self.name)
        return (self.bucket.root / self.name).read_bytes()


class FakeBucket:
    """对象 = root 下的文件。generations 记每个对象的代数，和 GCS 一样每次写入都变。"""

    def __init__(self, root: Path):
        self.root, self.generations, self.uploads = root, {}, []
        self._g = 1000
        self.before_upload = None
        for p in root.rglob("*"):                    # 已有的文件当作已有的对象
            if p.is_file():
                self.generations[p.relative_to(root).as_posix()] = self.next_generation()

    def next_generation(self):
        self._g += 1
        return self._g

    def blob(self, name):
        return FakeBlob(self, name)

    def get_blob(self, name):
        return FakeBlob(self, name) if name in self.generations else None


@pytest.fixture
def bucket_store(tmp_path):
    root = tmp_path / "data"
    Store.init(root)
    bucket = FakeBucket(root)
    writer = gcs.install(Settings(data_root=root, data_bucket="quantlab-data-test"), bucket=bucket)
    yield root, bucket, writer
    gcs.uninstall()


def calendar(days):
    return pd.DataFrame({"date": pd.to_datetime(days), "is_half_day": [False] * len(days)})


def test_local_mode_installs_nothing(tmp_path):
    assert gcs.install(Settings(data_root=tmp_path)) is None
    assert store_mod._writer is None


def test_commit_goes_through_the_storage_api(bucket_store):
    root, bucket, writer = bucket_store
    s = Store(root)
    txn = s.begin("加日历")
    txn.write("calendar", calendar(["2024-01-02", "2024-01-03"]))
    version = txn.commit()
    assert bucket.uploads[-1] == "CURRENT"                                  # 最后一步才切换
    assert any(n.startswith("core/calendar/") for n in bucket.uploads)
    assert any(n == f"manifests/{version}.json" for n in bucket.uploads)
    assert writer.current() == version
    again = Store(root, writer.current())
    assert again.version == version and len(again.read("calendar")) == 2


def test_same_file_twice_is_written_once(bucket_store):
    root, bucket, _ = bucket_store
    generations = []
    for _ in range(2):
        txn = Store(root).begin()
        txn.write("calendar", calendar(["2024-01-02"]))
        txn.commit()
        [name] = {n for n in bucket.uploads if n.startswith("core/")}
        generations.append(bucket.generations[name])
    assert generations[0] == generations[1]                                  # 第二次遇到"已存在"，没有覆盖


def test_someone_else_committed_first(bucket_store):
    root, _, writer = bucket_store
    a, b = Store(root).begin(), Store(root).begin()
    a.write("calendar", calendar(["2024-01-02"]))
    b.write("calendar", calendar(["2024-01-03"]))
    first = a.commit()
    with pytest.raises(StoreConflict, match="打开时的版本"):
        b.commit()
    assert writer.current() == first


def test_race_between_read_and_switch_is_a_conflict(bucket_store):
    """读到 CURRENT 还是自己打开的版本，正要写的那一刻别人抢先改了：条件写入不满足，抛 StoreConflict。"""
    root, bucket, writer = bucket_store
    base = Store(root)
    txn = base.begin()
    txn.write("calendar", calendar(["2024-01-02"]))

    def sneak(name):
        if name == "CURRENT":
            bucket.before_upload = None
            bucket.blob("CURRENT").upload_from_string(b"someone-else")       # 别人的提交
    bucket.before_upload = sneak
    with pytest.raises(StoreConflict, match="代数"):
        txn.commit()
    assert writer.current() == "someone-else"


def test_rollback_and_object_names_with_prefix(tmp_path):
    root = tmp_path / "data"
    Store.init(root)
    bucket = FakeBucket(tmp_path / "bucket")
    try:
        writer = gcs.install(Settings(data_root=root, data_bucket="gs://quantlab-data-test/prod"), bucket=bucket)
        assert writer.name(root / "core" / "x.parquet") == "prod/core/x.parquet"
        with pytest.raises(ValueError, match="不在数据目录"):
            writer.name(tmp_path / "elsewhere")
        Store.rollback(root, Store(root).version)                            # 本地有这个清单，所以能回退
        assert bucket.uploads == ["prod/CURRENT"]
    finally:
        gcs.uninstall()


def test_missing_current_is_a_clear_error(tmp_path):
    writer = gcs.BucketWriter(tmp_path, FakeBucket(tmp_path))
    with pytest.raises(FileNotFoundError, match="还没有初始化"):
        writer.current()
    with pytest.raises(StoreConflict, match="还没有初始化"):
        writer.swap(tmp_path / "CURRENT", b"x", "y")


def test_probe_on_a_fake_bucket(fresh_store, tmp_path):
    """probe：读用时，再在 _probe/ 下验证提交、冲突、回退。正式的 CURRENT 不动。"""
    from quantlab.jobs import probe
    root = fresh_store.root
    before = (root / "CURRENT").read_text()
    try:
        settings = Settings(data_root=root, data_bucket="quantlab-data-test")
        writer = gcs.install(settings, bucket=FakeBucket(root))
        out = probe.run(settings, write=True, days=365 * 30, writer=writer)
    finally:
        gcs.uninstall()
    assert out["ok"], out
    assert out["read"]["rows"] > 0 and out["read"]["version"] == fresh_store.version
    w = out["write"]
    assert w["init_ok"] and w["commit_ok"] and w["conflict_ok"] and w["rollback_ok"] and w["mount_sees_new_current"]
    assert (root / "CURRENT").read_text() == before
    assert "/_probe/" in w["root"]
