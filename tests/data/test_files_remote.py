"""The results entry /files (quantlab/cloud/files.py): only the daily result files, read-only, behind a token. And pulling a version
from a master copy (sync.pull, ql data pull, ql data versions), here a directory standing in for the bucket."""
import argparse
import gzip
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from quantlab.cli import data as cli
from quantlab.cloud.app import create_app
from quantlab.core import settings as settings_mod
from quantlab.core.errors import QuantLabError
from quantlab.data import mirror, sync
from quantlab.data.store import Store

RAW = ("raw/fmp/historical-price-eod/non-split-adjusted/20261201T222631Z-0003.jsonl.gz",
       "raw/fmp/profile/20261203T222733Z-0000.jsonl.gz")
RESULT = "results/long_12m/2024-01-02.json"


def _put_gz(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(b"".join(json.dumps(x).encode() + b"\n" for x in lines)))


@pytest.fixture
def origin(store, tmp_path):
    """The master copy: a copy of the fake data directory, plus two archived responses, a model file and a daily result file."""
    root = tmp_path / "origin"
    shutil.copytree(store.root, root)
    for rel in RAW:
        _put_gz(root / rel, [{"symbol": "AAA", "close": 1.0}])
    (root / "models" / "m1").mkdir(parents=True)
    (root / "models" / "m1" / "model.json").write_text('{"w": 1}')
    (root / RESULT).parent.mkdir(parents=True)
    (root / RESULT).write_text('{"strategy": "long_12m"}' + " " * 3000)
    return root


@pytest.fixture
def client(origin):
    """The assembled service (create_app), whose master copy is origin. Read-only token r, master token a."""
    s = settings_mod.load({"QUANTLAB_MODE": "cloud", "QUANTLAB_DATA_ORIGIN": str(origin), "QUANTLAB_READ_TOKEN": "r", "QUANTLAB_API_TOKEN": "a",
                           "QUANTLAB_DATA": str(origin.parent / "srv")})
    return TestClient(create_app(s))


def _get(client, path, token="r", **params):
    return client.get(path, params=params or None, headers={"Authorization": f"Bearer {token}"} if token else {})


def _files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for layer in ("core", "features")
            for p in (root / layer).rglob("*.parquet")}


def test_the_entry_serves_only_results(client, origin):
    assert _get(client, f"/files/{RESULT}").content == (origin / RESULT).read_bytes()
    assert _get(client, f"/files/{RESULT}", token="a").status_code == 200                      # the master token works too
    assert _get(client, f"/files/{RESULT}", token="wrong").status_code == 401
    assert _get(client, f"/files/{RESULT}", token=None).status_code == 401
    assert _get(client, "/files", prefix="results/long_12m/").json() == {"names": [RESULT]}
    for bad in ("CURRENT", "manifests/x.json", RAW[1], "models/m1/model.json", "results/../CURRENT", "pyproject.toml"):
        assert _get(client, f"/files/{bad}").status_code == 404, bad                           # FMP's data is not handed out
    for prefix in ("core/", "raw/", "../"):
        assert _get(client, "/files", prefix=prefix).status_code == 404
    assert _get(client, "/files/results/long_12m/2099-01-01.json").status_code == 404
    assert client.put(f"/files/{RESULT}", content=b"x", headers={"Authorization": "Bearer a"}).status_code == 405
    assert client.post("/tasks/watchdog", headers={"Authorization": "Bearer r"}).status_code == 401  # the read-only token can only read


def test_big_files_are_sent_in_chunks(client, origin, monkeypatch):
    monkeypatch.setattr(sync, "CHUNK", 1000)                     # the service reads only 1000 bytes per chunk
    assert _get(client, f"/files/{RESULT}").content == (origin / RESULT).read_bytes()


def test_the_online_data_entry_is_gone():
    with pytest.raises(QuantLabError, match="gone"):
        sync.remote_of("https://api.example.run.app")
    assert isinstance(sync.remote_of("/tmp/x"), sync.LocalRemote)


def test_pull_copies_the_origin_and_skips_what_is_there(origin, tmp_path):
    local = tmp_path / "local"
    report = sync.pull(sync.remote_of(str(origin)), local, log=lambda *_: None)
    assert report.version == Store(origin).version == Store(local).version
    assert _files(local) == _files(origin) and report.downloaded == len(_files(origin))
    assert sync.pull(sync.remote_of(str(origin)), local, log=lambda *_: None).downloaded == 0


def _args(**kw):
    return argparse.Namespace(**{"remote": None, "version": None, "tables": None, "raw": False, "endpoint": None,
                                 "first": None, "last": None, **kw})


def test_ql_data_pull_defaults_to_the_configured_origin(origin, tmp_path, capsys):
    s = settings_mod.Settings(data_root=tmp_path / "local", mode="cloud", data_origin=str(origin), code_version="t")
    assert cli._pull(_args(), s) == 0
    assert Store(s.data_root).version == Store(origin).version and "Pulled version" in capsys.readouterr().out
    assert (s.data_root / mirror.MARK).read_text().strip() == str(origin)
    assert not (s.data_root / "raw").exists()
    assert cli._pull(_args(endpoint="profile"), s) == 2                            # a raw filter without --raw is a mistake
    assert cli._pull(_args(raw=True, endpoint="profile"), s) == 0
    assert "Raw: downloaded 1 files" in capsys.readouterr().out and (s.data_root / RAW[1]).exists() and not (s.data_root / RAW[0]).exists()
    none = settings_mod.Settings(data_root=tmp_path / "x", code_version="t")
    assert cli._pull(_args(), none) == 2


def test_ql_data_versions_lists_what_can_be_pulled(origin, tmp_path, capsys):
    """ql data versions (2026-12-04): the remote's versions newest first, the one its CURRENT names and the one this laptop has."""
    remote = sync.remote_of(str(origin))
    found = sync.versions(remote)
    names = [v["version"] for v in Store.versions(origin)]
    assert [v["version"] for v in found] == names
    assert [v["current"] for v in found] == [v["current"] for v in Store.versions(origin)]
    assert [v["version"] for v in sync.versions(remote, limit=1)] == names[:1]
    s = settings_mod.Settings(data_root=tmp_path / "local", mode="cloud", data_origin=str(origin), code_version="t")
    sync.pull(remote, s.data_root, version=names[-1])                              # this laptop has the oldest
    assert cli._versions(argparse.Namespace(remote=None, limit=20), s) == 0
    out = capsys.readouterr().out
    assert "newest" in out and "here" in out and names[-1] in out and "ql data pull --version" in out
    assert cli._versions(argparse.Namespace(remote=None, limit=20), settings_mod.Settings(data_root=tmp_path / "x", code_version="t")) == 2


def test_ql_data_info_shows_the_tables_or_says_to_update(store, tmp_path, capsys):
    assert cli._info(argparse.Namespace(), settings_mod.Settings(data_root=store.root, code_version="t")) == 0
    out = capsys.readouterr().out
    assert "prices_daily" in out and f"version {store.version}" in out and "Your tables" in out
    assert cli._info(argparse.Namespace(), settings_mod.Settings(data_root=tmp_path / "empty", code_version="t")) == 1
    assert "ql data update" in capsys.readouterr().out
