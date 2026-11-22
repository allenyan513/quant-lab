"""本机的数据目录是正本的只读副本（quantlab/data/mirror.py）。正本用一个目录代替桶。"""
import os
import shutil
import time
from datetime import date

import pytest

from quantlab.contracts.errors import QuantLabError, StoreReadOnly
from quantlab.core.settings import Settings
from quantlab.data import mirror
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


def test_first_sync_then_only_asks_when_stale(tmp_path, origin):
    s, said = _settings(tmp_path, origin), []
    v = mirror.ensure_fresh(s, log=said.append)
    assert v == Store(origin).version == Store(s.data_root).version and "对齐到" in said[0]
    assert mirror.is_mirror(s.data_root) and not mirror.is_mirror(origin)            # 标记只在本机，不进正本
    assert len(DataPortal(Store(s.data_root)).sessions()) == len(DataPortal(Store(origin)).sessions())

    txn = Store(origin).begin("正本上的每日更新")                                     # 正本有了新版本
    txn.write("calendar", Store(origin).read("calendar"), replace_table=True)
    newer = txn.commit()
    assert mirror.ensure_fresh(s, log=said.append) == v and len(said) == 1           # 一小时内对齐过：不问正本
    old = time.time() - mirror.FRESH_SECONDS - 5
    os.utime(s.data_root / mirror.STAMP, (old, old))
    assert mirror.ensure_fresh(s, log=said.append) == newer == Store(s.data_root).version
    assert mirror.ensure_fresh(s, force=True, log=said.append) == newer and len(said) == 2   # 已经一致：不下载、不出声


def test_offline_keeps_the_local_version(tmp_path, origin):
    s, said = _settings(tmp_path, origin), []
    v = mirror.ensure_fresh(s, log=said.append)
    gone = _settings(tmp_path, tmp_path / "没有这个正本")
    assert mirror.ensure_fresh(gone, force=True, log=said.append) == v
    assert "没连上正本" in said[-1] and v in said[-1]


def test_not_a_mirror_without_origin_or_on_the_cloud(tmp_path, origin):
    assert mirror.ensure_fresh(Settings(data_root=tmp_path / "a")) is None and not (tmp_path / "a").exists()
    cloud = Settings(data_root=tmp_path / "b", data_origin=str(origin), data_bucket="some-bucket")
    assert mirror.ensure_fresh(cloud) is None and mirror.upload(cloud, tmp_path / "b" / "runs") == 0


def test_mirror_is_read_only(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    local = Store(s.data_root)
    with pytest.raises(StoreReadOnly, match="只读副本"):
        local.begin("本机想写")
    with pytest.raises(StoreReadOnly):
        Store.rollback(s.data_root, local.version)
    Store(origin).begin("正本照常能写").abort()


def test_upload_runs_and_models(tmp_path, origin):
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    run = s.data_root / "runs" / "20261122T000000-abcdef"
    (run / "sub").mkdir(parents=True)
    (run / "run.json").write_text("{}")
    (run / "sub" / "x.txt").write_text("内容")
    assert mirror.upload(s, run, log=lambda *_: None) == 2
    assert (origin / "runs" / run.name / "sub" / "x.txt").read_text() == "内容"
    with pytest.raises(QuantLabError, match="只有 runs/ 和 models/"):
        mirror.upload(s, s.data_root / "core")
    model = s.data_root / "models" / "m1" / "model.json.gz"                         # 模型文件：写了就不改
    model.parent.mkdir(parents=True)
    model.write_bytes(b"one")
    assert mirror.upload(s, model.parent, log=lambda *_: None) == 1
    assert mirror.upload(s, model.parent, log=lambda *_: None) == 1                 # 同样的内容：可以再传
    model.write_bytes(b"two")
    with pytest.raises(FileExistsError, match="写了就不改"):
        mirror.upload(s, model.parent, log=lambda *_: None)
    assert (origin / "models" / "m1" / "model.json.gz").read_bytes() == b"one"
    (run / "run.json").write_text('{"x": 1}')                                        # 运行目录：照常覆盖
    mirror.upload(s, run, log=lambda *_: None)
    assert (origin / "runs" / run.name / "run.json").read_text() == '{"x": 1}'


def test_writing_goes_to_both_under_the_pipeline_lock(tmp_path, origin, connect):
    """研究用的因子表：拿流水线的锁，写的东西同时进正本和本机；锁被占着就报错，不硬写。"""
    from quantlab.core.db import advisory_lock
    from quantlab.factors.api import build_features, write_features
    from quantlab.jobs.daily import PIPELINE_LOCK
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    before = Store(origin).version
    with mirror.writing(s, connect):
        local = Store(s.data_root)
        df = build_features(DataPortal(local), [date(2024, 6, 3)], grid="D", names=["roic"])
        from quantlab.factors.api import merge_existing
        version = write_features(local, merge_existing(DataPortal(local), df), note="研究：补一天")
    assert Store(origin).version == Store(s.data_root).version == version != before
    a = Store(origin).read("features", where="date = '2024-06-03' and grid = 'D'")
    b = Store(s.data_root).read("features", where="date = '2024-06-03' and grid = 'D'")
    assert len(a) == len(b) > 0
    with pytest.raises(StoreReadOnly):                                               # 出了 writing：又是只读
        Store(s.data_root).begin()
    with connect() as other, advisory_lock(other, PIPELINE_LOCK) as got:
        assert got
        with pytest.raises(QuantLabError, match="拿不到写数据的锁"), mirror.writing(s, connect):
            pass
    assert Store(origin).version == version


def test_study_uploads_its_run_dir(tmp_path, origin):
    from quantlab.research import experiments as E
    s = _settings(tmp_path, origin)
    mirror.ensure_fresh(s, log=lambda *_: None)
    with E.study("short_ml_signal", {"a": 1}, store=Store(s.data_root), settings=s) as run:
        run.summary = {"main": 1.0}
    assert (origin / "runs" / run.run_id / "run.json").exists()
