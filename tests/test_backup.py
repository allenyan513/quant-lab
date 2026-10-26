"""qf/data/backup.py: snapshots keep the store's version, uploads are complete
and checked, restores give back the same version - against an in-memory R2."""

import hashlib
from datetime import datetime, timezone

import pandas as pd
import pytest

from qf import DataStore
from qf.data import backup


class FakeR2:
    bucket = "test"

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.puts = 0

    def put(self, key, body, sha):
        data = body.read_bytes() if hasattr(body, "read_bytes") else body
        assert hashlib.sha256(data).hexdigest() == sha, "R2 would refuse: payload sha256 differs"
        self.objects[key] = data
        self.puts += 1

    def head(self, key):
        return len(self.objects[key]) if key in self.objects else None

    def get(self, key, dest):
        if key not in self.objects:
            raise FileNotFoundError(key)
        dest.write_bytes(self.objects[key])
        return hashlib.sha256(self.objects[key]).hexdigest()

    def list(self, prefix):
        return sorted({prefix + k[len(prefix):].split("/")[0] + "/" for k in self.objects if k.startswith(prefix)})


def make_store(root, days=3) -> DataStore:
    s = DataStore(root)
    s.write("calendar", pd.DataFrame({"date": pd.bdate_range("2026-09-01", periods=days)}))
    s.write("french", pd.DataFrame({"month": pd.period_range("2026-01", periods=days, freq="M"), "rf": 0.003}))
    return s


def test_snapshot_keeps_version_and_is_idempotent(tmp_path):
    store = make_store(tmp_path / "qf")
    snap = backup.snapshot(store, root=tmp_path / "bk")
    assert snap.name == f"2026-09-03_{store.version()}"
    assert DataStore(snap).version() == store.version()
    assert backup.snapshot(store, root=tmp_path / "bk") == snap
    assert [p.name for p in (tmp_path / "bk").iterdir()] == [snap.name]


def test_snapshot_keeps_newest(tmp_path):
    root = tmp_path / "bk"
    for days in range(2, 6):
        backup.snapshot(make_store(tmp_path / f"qf{days}", days), root=root, keep=2)
    assert [p.name[:10] for p in sorted(root.iterdir())] == ["2026-09-04", "2026-09-07"]


def test_upload_then_restore(tmp_path):
    store = make_store(tmp_path / "qf")
    r2 = FakeR2()
    snap = backup.snapshot(store, root=tmp_path / "bk")
    prefix = backup.upload(snap, r2)
    assert prefix + "backup.json" in r2.objects
    assert backup.remote(r2) == [snap.name]

    n = r2.puts
    backup.upload(snap, r2)                          # complete already: nothing sent
    assert r2.puts == n

    out = backup.restore(snap.name, tmp_path / "restored", r2)
    assert DataStore(out).version() == store.version()
    pd.testing.assert_frame_equal(DataStore(out).read("calendar"), store.read("calendar"))
    with pytest.raises(SystemExit):                  # never overwrites
        backup.restore(snap.name, out, r2)


def test_restore_refuses_damaged_file(tmp_path):
    r2 = FakeR2()
    snap = backup.snapshot(make_store(tmp_path / "qf"), root=tmp_path / "bk")
    prefix = backup.upload(snap, r2)
    r2.objects[prefix + "calendar.parquet"] += b"x"
    with pytest.raises(RuntimeError, match="sha256"):
        backup.restore(snap.name, tmp_path / "restored", r2)
    assert not (tmp_path / "restored").exists()


def test_incomplete_upload_is_not_restorable(tmp_path):
    r2 = FakeR2()
    snap = backup.snapshot(make_store(tmp_path / "qf"), root=tmp_path / "bk")
    prefix = backup.upload(snap, r2)
    del r2.objects[prefix + "backup.json"]           # cut off before the marker
    with pytest.raises(SystemExit, match="no complete snapshot"):
        backup.restore(snap.name, tmp_path / "restored", r2)


def test_signature_v4_matches_aws_test_suite():
    """AWS's published SigV4 test case 'get-vanilla'."""
    now = datetime(2015, 8, 30, 12, 36, tzinfo=timezone.utc)
    auth = backup.sign("GET", "example.amazonaws.com", "/", {},
                       {"host": "example.amazonaws.com", "x-amz-date": "20150830T123600Z"}, backup.EMPTY_SHA,
                       "AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", now,
                       region="us-east-1", service="service")
    assert auth == ("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
                    "SignedHeaders=host;x-amz-date, "
                    "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31")
