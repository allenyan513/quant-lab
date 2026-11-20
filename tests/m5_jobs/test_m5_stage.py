"""首次装载只传当前版本（quantlab/jobs/stage.py）。"""
import json

import pytest

from quantlab.data.store import Store
from quantlab.jobs.stage import stage


def test_stage_only_the_current_version(fresh_store, tmp_path):
    root = fresh_store.root
    old_files = {p.relative_to(root).as_posix() for p in root.rglob("*.parquet")}
    txn = fresh_store.begin("再来一个版本，留下一个旧文件")
    txn.write("calendar", fresh_store.read("calendar").head(5), replace_table=True)
    new = txn.commit()
    (root / "raw" / "fmp").mkdir(parents=True, exist_ok=True)
    (root / "raw" / "fmp" / "_usage.json").write_text(json.dumps({"2024-12-31": 1}))

    out = stage(root, tmp_path / "up")
    up = tmp_path / "up"
    assert out["version"] == new and (up / "CURRENT").read_text() == new
    assert (up / "raw" / "fmp" / "_usage.json").exists()
    staged = Store(up)                                          # 摆出来的目录本身就是一个完整的数据目录
    assert staged.version == new and len(staged.read("calendar")) == 5
    assert staged.read("prices_daily").shape == Store(root).read("prices_daily").shape
    staged_files = {p.relative_to(up).as_posix() for p in up.rglob("*.parquet")}
    current = {p["path"] for t in staged.manifest["tables"].values() for p in t["partitions"].values()}
    assert staged_files == current                              # 只有当前版本引用的文件
    assert old_files - current                                  # 旧版本的日历文件留在本机，没传
    assert [p.stem for p in (up / "manifests").iterdir()] == [new]
    assert Store(root).version == new                           # 源目录没动


def test_target_must_be_empty(fresh_store, tmp_path):
    (tmp_path / "up").mkdir()
    (tmp_path / "up" / "x").write_text("x")
    with pytest.raises(FileExistsError):
        stage(fresh_store.root, tmp_path / "up")
