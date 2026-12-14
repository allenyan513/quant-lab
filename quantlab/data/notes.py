"""Small files kept beside the data that change in place: run records, check results, issues, review verdicts (2026-12-14).

They replace the Postgres tables job_runs, data_checks, data_issues and data_reviews: QuantLab keeps no database.
They live in the data directory (not in a manifest: they are not table data, and a rollback of the data leaves them alone):

    <root>/jobs/runs/<day>.json         run records of the daily pipeline for one day (quantlab/core/runs.py)
    <root>/jobs/checks/<day>.json       each update's check results for one trading day; jobs/checks/last.json names the latest day
    <root>/jobs/issues.json             issues an update found for a human (a pending split...), quantlab/data/quality.py
    <root>/reviews.csv                  human verdicts on suspect values and splits (ql admin data review)

With a master copy (QUANTLAB_DATA_ORIGIN, quantlab/data/mirror.py) every read fetches the file again and every write is pushed
to the master as well, so the cloud pipeline and the owner's laptop see the same notes. Writers hold the pipeline lock
(quantlab/data/lock.py) or are a human's command; there is no merge of two writers.
"""
import json
from pathlib import Path

from . import mirror, sync


def read_bytes(settings, rel: str) -> bytes | None:
    """The file's content (read from the master when there is one, and kept locally); None if it does not exist.
    The master unreachable: an error, not the local copy (a stale verdict list or run record would mislead)."""
    path = Path(settings.data_root) / rel
    if mirror.enabled(settings):
        try:
            data = sync.remote_of(settings.data_origin).read(rel)
        except FileNotFoundError:
            return None
        sync._put(path, data)
        return data
    return path.read_bytes() if path.exists() else None


def write_bytes(settings, rel: str, data: bytes) -> None:
    """Write the file locally, then to the master if there is one (overwriting: these files change in place)."""
    sync._put(Path(settings.data_root) / rel, data)
    if mirror.enabled(settings):
        sync.remote_of(settings.data_origin).write(rel, data, overwrite=True)


def read_json(settings, rel: str, default=None):
    data = read_bytes(settings, rel)
    return default if data is None else json.loads(data)


def write_json(settings, rel: str, value) -> None:
    write_bytes(settings, rel, json.dumps(value, ensure_ascii=False, indent=1, default=str).encode())
