"""Publish one day of grades: write the content text and each stock's grade row, take the next published sequence
number; detect duplicates and conflicts.

**Each "product + date + model version" is published once**, a promise to the website: published grades never change;
corrections use a new version number. Two layers guard this:
  1. first check here whether it was published: if so compare content hashes, same -> duplicate, different ->
     conflict, and neither publishes;
  2. the database unique index job_runs_one_published (sql/001): if someone else publishes between the check and the
     write, the write is rejected; we catch the UniqueViolation and decide as in 1.
The duplicate/conflict logic is carried over from _finish_backtest in legends/qc-lab/qclab/grades/job.py.

The content hash and canonical form live in quantlab/sweetvaluelab/contracts/payload.py (the contract with the
website); imported here, not copied.
"""
from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID

import psycopg

from quantlab.core import runs
from quantlab.core.log import log
from quantlab.sweetvaluelab.contracts.payload import payload_hash, to_text

from . import store


@dataclass(frozen=True)
class Published:
    state: Literal["published", "duplicate", "conflict"]
    seq: int | None                  # published sequence number; only for published
    payload_hash: str


def publish(conn, product: str, body: dict, run_id: UUID) -> Published:
    """Publish body inside the caller's transaction and set the run_id run record to the matching state."""
    text, digest = to_text(body), payload_hash(body)
    as_of, version = date.fromisoformat(body["as_of"]), body["model_version"]
    runs.note(conn, run_id, data_through=date.fromisoformat(body["data_through"]),
              universe_name=body["universe"]["name"], universe_size=body["universe"]["size"],
              counts=body["counts"], schema_version=body["schema_version"], payload_hash=digest)
    existing = runs.published(conn, product, as_of, version)
    if existing is None:
        try:
            with conn.transaction():                     # savepoint: a unique-index clash rolls back only this part
                seq = runs.publish(conn, run_id, text)
                store.write_rows(conn, body)
            log("grades.published", product=product, as_of=as_of, model_version=version, seq=seq,
                counts=body["counts"])
            return Published("published", seq, digest)
        except psycopg.errors.UniqueViolation:           # someone else published between the check and the write
            existing = runs.published(conn, product, as_of, version)
            if existing is None:                         # a clash on some other key (should not happen): re-raise
                raise
    same = existing["payload_hash"] == digest
    runs.finish(conn, run_id, "duplicate" if same else "conflict",
                error=None if same else f"和已发布的那次运行 {existing['run_id']} 的内容不同")
    log("grades.duplicate" if same else "grades.conflict", severity="INFO" if same else "WARNING",
        product=product, as_of=as_of, model_version=version, published_run=existing["run_id"])
    return Published("duplicate" if same else "conflict", None, digest)
