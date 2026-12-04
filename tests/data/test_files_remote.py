"""The data entry: the online /files (quantlab/api/files.py) and the local HttpRemote (quantlab/data/sync.py). Read only, except adding the files
of a registered run (PUT /files/runs/<run_id>/..., write-once).
The master copy is a directory standing in for the bucket; HttpRemote connects to the assembled service through FastAPI's TestClient."""
import gzip
import hashlib
import json
import shutil
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from quantlab.api.app import create_app
from quantlab.core import settings as settings_mod
from quantlab.core.errors import QuantLabError, StoreReadOnly
from quantlab.data import mirror, sync
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

URL = "http://testserver"
RAW = ("raw/fmp/historical-price-eod/non-split-adjusted/20261201T222631Z-0003.jsonl.gz",
       "raw/fmp/profile/20261203T222733Z-0000.jsonl.gz")


def _put_gz(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(b"".join(json.dumps(x).encode() + b"\n" for x in lines)))


@pytest.fixture
def origin(store, tmp_path):
    """The master copy: a copy of the fake data directory, plus two archived responses, a progress file and a model file."""
    root = tmp_path / "origin"
    shutil.copytree(store.root, root)
    for rel in RAW:
        _put_gz(root / rel, [{"symbol": "AAA", "close": 1.0}])
    (root / "raw" / "_load.json").write_text("{}")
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
    for bad in ("manifests/../pyproject.toml", "raw/../../pyproject.toml", "pyproject.toml"):
        with pytest.raises(FileNotFoundError):
            r.read(bad)
    with pytest.raises(FileNotFoundError):
        r.read("manifests/no-such-version.json")
    assert client.get("/files", params={"prefix": "../"}, headers={"Authorization": "Bearer r"}).status_code == 404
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

    def args(**kw):
        return argparse.Namespace(**{"remote": None, "version": None, "tables": None, "raw": False, "endpoint": None,
                                     "first": None, "last": None, **kw})

    assert cli._pull(args(), s) == 0
    assert Store(s.data_root).version == Store(origin).version and "Pulled version" in capsys.readouterr().out
    assert (s.data_root / mirror.MARK).read_text().strip() == URL                 # models and run directories used later are also downloaded from the entry
    assert not (s.data_root / "raw").exists()
    assert cli._pull(args(endpoint="profile"), s) == 2                            # a raw filter without --raw is a mistake
    assert cli._pull(args(raw=True, endpoint="profile"), s) == 0
    assert "Raw: downloaded 1 files" in capsys.readouterr().out and (s.data_root / RAW[1]).exists() and not (s.data_root / RAW[0]).exists()
    none = settings_mod.Settings(data_root=tmp_path / "x", code_version="t")
    assert cli._pull(args(), none) == 2


def test_raw_is_readable_but_not_writable_and_pull_takes_it_only_with_raw(client, origin, tmp_path):
    """raw/ (archived FMP responses) is served since 2026-12-04: ql data pull --raw fetches it, plain pull does not."""
    local = tmp_path / "local"
    sync.pull(_remote(client), local, log=lambda *_: None)
    assert not (local / "raw").exists()                                                       # plain pull: tables only
    report = sync.pull_raw(_remote(client), local, log=lambda *_: None)
    assert report.downloaded == 2 and {p.relative_to(local).as_posix() for p in (local / "raw").rglob("*") if p.is_file()} == set(RAW)
    assert (local / RAW[0]).read_bytes() == (origin / RAW[0]).read_bytes()
    assert sync.pull_raw(_remote(client), local, log=lambda *_: None).skipped == 2             # again: already here
    with pytest.raises(StoreReadOnly):
        _remote(client).write(RAW[1], b"x")
    put = client.put(f"/files/{RAW[1]}", content=b"x", headers={"Authorization": "Bearer r"})
    assert put.status_code == 404 and (origin / RAW[1]).read_bytes() != b"x"


def test_ql_data_versions_lists_what_can_be_pulled(client, origin, tmp_path, monkeypatch, capsys):
    """ql data versions (2026-12-04): the remote's versions newest first, the one its CURRENT names and the one this laptop has."""
    import argparse

    from quantlab.cli import data as cli
    remote = _remote(client)
    found = sync.versions(remote)
    names = [v["version"] for v in Store.versions(origin)]
    assert [v["version"] for v in found] == names                                   # newest first, the same as the master's own list
    assert [v["current"] for v in found] == [v["current"] for v in Store.versions(origin)]
    assert [v["version"] for v in sync.versions(remote, limit=1)] == names[:1]

    real = sync.remote_of
    monkeypatch.setattr(sync, "remote_of", lambda spec: remote if spec == URL else real(spec))
    s = settings_mod.Settings(data_root=tmp_path / "local", data_origin=URL, code_version="t")
    sync.pull(remote, s.data_root, version=names[-1])                              # this laptop has the oldest
    assert cli._versions(argparse.Namespace(remote=None, limit=20), s) == 0
    out = capsys.readouterr().out
    assert "newest" in out and "here" in out and names[-1] in out and "ql data pull --version" in out
    assert cli._versions(argparse.Namespace(remote=None, limit=20), settings_mod.Settings(data_root=tmp_path / "x", code_version="t")) == 2


def test_ql_data_info_shows_the_tables_or_says_to_pull(store, tmp_path, capsys):
    import argparse

    from quantlab.cli import data as cli
    assert cli._info(argparse.Namespace(), settings_mod.Settings(data_root=store.root, code_version="t")) == 0
    out = capsys.readouterr().out
    assert "prices_daily" in out and f"version {store.version}" in out and "Your tables" in out
    assert cli._info(argparse.Namespace(), settings_mod.Settings(data_root=tmp_path / "empty", code_version="t")) == 1
    assert "ql data pull" in capsys.readouterr().out


@pytest.mark.parametrize("old, new", [
    ("每日更新 2026-11-25", "Daily update 2026-11-25"),
    ("因子表 2026-11-27（每日流水线）", "features 2026-11-27 (daily pipeline)"),
    ("因子表 2026-11-02..2026-11-02（M）", "features 2026-11-02..2026-11-02 (M)"),
    ("因子表 2025-11-20..2026-11-19（D）", "features 2025-11-20..2026-11-19 (D)"),
    ("回补因子表：D-2008 … D-2026（本机算，一次推上去）", "features backfill: D-2008 … D-2026 (computed on a laptop, pushed at once)"),
    ("features 2026-12-04 (daily pipeline)", "features 2026-12-04 (daily pipeline)"),
])
def test_old_chinese_version_notes_are_shown_in_english(old, new):
    """The 12 manifests on the bucket from before 2026-11-26 have these note shapes (ql data versions shows them)."""
    assert sync.english_note(old) == new
