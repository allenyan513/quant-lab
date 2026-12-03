"""The data entry: the online /files (quantlab/api/files.py) and the local HttpRemote (quantlab/data/sync.py). Read only, except adding the files
of a registered run (PUT /files/runs/<run_id>/..., write-once).
The master copy is a directory standing in for the bucket; HttpRemote connects to the assembled service through FastAPI's TestClient."""
import hashlib
import shutil
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.contracts.errors import QuantLabError, StoreReadOnly
from quantlab.core import settings as settings_mod
from quantlab.data import mirror, sync
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

URL = "http://testserver"


@pytest.fixture
def origin(store, tmp_path):
    """The master copy: a copy of the fake data directory, plus a raw/ file and a model file."""
    root = tmp_path / "origin"
    shutil.copytree(store.root, root)
    (root / "raw").mkdir(exist_ok=True)
    (root / "raw" / "secret.json").write_text("{}")
    (root / "models" / "m1").mkdir(parents=True)
    (root / "models" / "m1" / "model.json").write_text('{"w": 1}')
    return root


REGISTERED = {"r1", "20261129T120000-abc123"}          # the runs the fake database knows


class _Rows:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _Conn:
    def execute(self, sql, args=()):
        return _Rows({"?column?": 1} if "from experiments" in sql and args[0] in REGISTERED else None)


@contextmanager
def _connect():
    yield _Conn()


@pytest.fixture
def client(origin):
    """The assembled service (create_app), whose master copy is origin. Read-only token r, master token a."""
    s = settings_mod.load({"QUANTLAB_DATA_ORIGIN": str(origin), "QCLAB_READ_TOKEN": "r", "QCLAB_API_TOKEN": "a",
                           "QUANTLAB_DATA": str(origin.parent / "srv")})
    return TestClient(create_app(s, connect=_connect))


def _remote(client, token="r"):
    return sync.HttpRemote(URL, token=token, client=client)


def _files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for layer in ("core", "features")
            for p in (root / layer).rglob("*.parquet")}


def test_pull_through_the_read_only_entry_matches_the_origin(client, origin, tmp_path):
    local = tmp_path / "local"
    report = sync.pull(_remote(client), local, log=lambda *_: None)
    assert report.version == Store(origin).version == Store(local).version
    assert _files(local) == _files(origin) and report.downloaded == len(_files(origin))
    assert sync.pull(_remote(client), local, log=lambda *_: None).downloaded == 0              # pull again: everything is already there


def test_tokens_paths_and_missing_files(client):
    assert _remote(client, token="a").read("CURRENT") == _remote(client).read("CURRENT")       # the master token works too
    with pytest.raises(QuantLabError, match="token"):
        _remote(client, token="wrong").read("CURRENT")
    assert client.get("/files/CURRENT").status_code == 401                                       # no token
    assert client.post("/tasks/watchdog", headers={"Authorization": "Bearer r"}).status_code == 401  # the read-only token can only read data
    r = _remote(client)
    for bad in ("raw/secret.json", "manifests/../raw/secret.json", "pyproject.toml"):
        with pytest.raises(FileNotFoundError):
            r.read(bad)
    with pytest.raises(FileNotFoundError):
        r.read("manifests/no-such-version.json")
    assert client.get("/files", params={"prefix": "raw/"}, headers={"Authorization": "Bearer r"}).status_code == 404
    assert r.names("models/") == ["models/m1/model.json"]
    assert r.read("models/m1/model.json") == b'{"w": 1}'


def test_big_files_are_sent_in_chunks(client, origin, monkeypatch):
    monkeypatch.setattr(sync, "CHUNK", 1000)                     # the service reads only 1000 bytes per chunk
    entry = next(iter(Store(origin).manifest["tables"]["prices_daily"]["partitions"].values()))
    data = _remote(client).read(entry["path"])
    assert len(data) > 1000 and hashlib.sha256(data).hexdigest() == entry["sha256"]


def test_a_mirror_on_the_read_only_entry_reads_and_only_adds_run_files(client, origin, tmp_path, monkeypatch):
    real = sync.remote_of
    monkeypatch.setattr(sync, "remote_of", lambda spec: _remote(client) if spec == URL else real(spec))
    s = settings_mod.Settings(data_root=tmp_path / "local", data_origin=URL, code_version="t")
    assert mirror.read_only(s)
    v = mirror.ensure_fresh(s, log=lambda *_: None)
    assert v == Store(origin).version
    local = Store(s.data_root)
    assert len(DataPortal(local).sessions()) == len(DataPortal(Store(origin)).sessions())    # download only when used
    assert mirror.local_file(s.data_root, "models/m1/model.json").read_text() == '{"w": 1}'

    with pytest.raises(StoreReadOnly, match="read-only"):
        with mirror.writing(s):
            pass
    with pytest.raises(StoreReadOnly):
        mirror.rollback(s, v)
    run = s.data_root / "runs" / "r1"
    (run / "insights").mkdir(parents=True)
    (run / "a.txt").write_text("x")
    (run / "insights" / "2024-01-02.json").write_text("{}")
    said = []
    assert mirror.upload(s, run, log=said.append) == 2 and "uploaded runs/r1" in said[0]       # a registered run: its files go up (2026-11-29)
    assert (origin / "runs" / "r1" / "a.txt").read_text() == "x" and (origin / "runs" / "r1" / "insights" / "2024-01-02.json").exists()
    assert mirror.upload(s, run, log=said.append) == 2                                        # again with the same content: fine
    (run / "a.txt").write_text("changed")
    assert mirror.upload(s, run, log=said.append) == 1 and "first copy kept: a.txt" in said[-1]
    assert (origin / "runs" / "r1" / "a.txt").read_text() == "x"                              # written once
    other = s.data_root / "runs" / "r9"
    other.mkdir()
    (other / "a.txt").write_text("x")
    with pytest.raises(QuantLabError, match="not registered"):
        mirror.upload(s, other, log=said.append)
    models = s.data_root / "models" / "m2"
    models.mkdir(parents=True)
    (models / "model.json").write_text("{}")
    assert mirror.upload(s, models, log=said.append) == 0 and "stays local" in said[-1]       # nothing else goes up
    with pytest.raises(StoreReadOnly):
        _remote(client).write("CURRENT", b"x")
    with pytest.raises(StoreReadOnly):
        local.begin("wants to write")
    assert Store(origin).version == v                                                         # the master copy did not change


def test_put_only_adds_files_of_a_registered_run(client, origin):
    h = {"Authorization": "Bearer r"}
    ok = "/files/runs/20261129T120000-abc123/charts/Equity.json"
    assert client.put(ok, content=b"{}").status_code == 401                                   # a token is needed
    assert client.put(ok, content=b"{}", headers=h).json() == {"written": ok[len("/files/"):], "bytes": 2}
    assert client.put(ok, content=b"{}", headers=h).status_code == 200                       # the same again
    assert client.put(ok, content=b"{ }", headers=h).status_code == 409                      # other content
    for bad in ("/files/manifests/x.json", "/files/results/long_12m/2024-01-02.json", "/files/CURRENT", "/files/runs/../CURRENT",
                "/files/runs/unknown-run/a.txt", "/files/runs/r1"):
        assert client.put(bad, content=b"x", headers=h).status_code == 404, bad
    assert (origin / "runs" / "20261129T120000-abc123" / "charts" / "Equity.json").read_bytes() == b"{}"


def test_remote_of_and_read_only():
    assert sync.read_only("https://api.example.run.app") and not sync.read_only("gs://b") and not sync.read_only(None)
    assert isinstance(sync.remote_of("https://api.example.run.app"), sync.HttpRemote)
    assert not isinstance(sync.remote_of("/tmp/x"), sync.HttpRemote)


def test_ql_data_pull_defaults_to_the_configured_origin(client, origin, tmp_path, monkeypatch, capsys):
    import argparse

    from quantlab.cli import data as cli
    real = sync.remote_of
    monkeypatch.setattr(sync, "remote_of", lambda spec: _remote(client) if spec == URL else real(spec))
    s = settings_mod.Settings(data_root=tmp_path / "local", data_origin=URL, code_version="t")
    assert cli._pull(argparse.Namespace(remote=None, version=None, tables=None), s) == 0
    assert Store(s.data_root).version == Store(origin).version and "Pulled version" in capsys.readouterr().out
    assert (s.data_root / mirror.MARK).read_text().strip() == URL                 # models and run directories used later are also downloaded from the entry
    none = settings_mod.Settings(data_root=tmp_path / "x", code_version="t")
    assert cli._pull(argparse.Namespace(remote=None, version=None, tables=None), none) == 2
