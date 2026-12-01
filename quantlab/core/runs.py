"""job_runs: every run of the daily pipeline (sql/001_init.sql, trimmed by sql/041_drop_grades.sql).

Moved from legends/qc-lab/qclab/core/runs.py. Each function takes an open connection and executes one statement.
Differences from the old version: start no longer takes a QC project number, it records the code version and data version instead; the fields note can fill changed.

States: running -> succeeded / failed.

Values of product: data (data update), features (feature build), and one per live strategy (its id, e.g. long_12m: the results step of
the daily pipeline, model_version = the strategy's version). data and features have model_version "-"; role is always "primary".
The grade runs (grades, grades_short) and their publish columns were dropped by sql/041 after the grading was
removed from the platform (2026-11-27).
"""
import uuid

FIELDS = ("data_through", "data_version")
COLUMNS = ("run_id, product, as_of, model_version, role, status, attempt, execution, started_at, finished_at, "
           "error_kind, error, data_through, code_version, data_version")


def start(conn, product, as_of, model_version, role, *, code_version, data_version=None, execution=None,
          started_at=None):
    """Create a running record. The attempt number continues from earlier attempts with the same key (product, as_of, model_version).
    started_at defaults to the database clock. Returns (run_id, attempt number)."""
    attempt = conn.execute("select count(*) + 1 as n from job_runs where product = %s and as_of = %s and model_version = %s",
                           (product, as_of, model_version)).fetchone()["n"]
    run_id = uuid.uuid4()
    conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, execution, "
                 "code_version, data_version, started_at) "
                 "values (%s, %s, %s, %s, %s, 'running', %s, %s, %s, %s, coalesce(%s, now()))",
                 (run_id, product, as_of, model_version, role, attempt, execution, code_version, data_version,
                  started_at))
    return run_id, attempt


def note(conn, run_id, **fields):
    """Record facts learned along the way on this record (data version, data through)."""
    bad = set(fields) - set(FIELDS)
    if bad:
        raise ValueError(f"not job_runs fields: {sorted(bad)}")
    if not fields:
        return
    names = sorted(fields)
    values = [fields[n] for n in names]
    conn.execute(f"update job_runs set {', '.join(f'{n} = %s' for n in names)} where run_id = %s", (*values, run_id))


def finish(conn, run_id, status, error_kind=None, error=None):
    """Finish a run as failed (succeed() is the other way out)."""
    if status != "failed":
        raise ValueError(status)
    conn.execute("update job_runs set status = %s, error_kind = %s, error = %s, finished_at = now() where run_id = %s",
                 (status, error_kind, None if error is None else str(error)[:4000], run_id))


def succeed(conn, run_id):
    """Mark a run as succeeded."""
    conn.execute("update job_runs set status = 'succeeded', finished_at = now() where run_id = %s", (run_id,))


ABANDONED = "abandoned: the process stopped before it finished this record (instance stopped or request cut off)"


def close_abandoned(conn):
    """Mark every running record as failed (internal), finished_at left empty. Call only while holding the pipeline lock
    (jobs.daily.PIPELINE_LOCK): every record is started under that lock, so if we hold it nothing is really running, and a
    running record means its process died before it could finish it. Returns the records closed."""
    return conn.execute("update job_runs set status = 'failed', error_kind = 'internal', error = %s "
                        "where status = 'running' returning run_id, product, as_of, started_at", (ABANDONED,)).fetchall()


def failed_attempts(conn, product, as_of, model_version, not_counted=()):
    """How many times a key has failed, not counting the failure kinds in not_counted."""
    return conn.execute("select count(*) as n from job_runs where product = %s and as_of = %s and model_version = %s "
                        "and status = 'failed' and not (coalesce(error_kind, '') = any(%s))",
                        (product, as_of, model_version, list(not_counted))).fetchone()["n"]


def last_run(conn, product, as_of, model_version):
    """The most recent run of a key, whatever its state; None if there is none."""
    return conn.execute(f"select {COLUMNS} from job_runs where product = %s and as_of = %s and model_version = %s "
                        "order by attempt desc limit 1", (product, as_of, model_version)).fetchone()


def search(conn, product, first=None, last=None, model_version=None, status=None, limit=100, before=None):
    """Run records, newest first, filterable; before = started_at for paging. product=None: all products."""
    where, args = (["product = %s"], [product]) if product is not None else (["true"], [])
    for cond, value in (("as_of >= %s", first), ("as_of <= %s", last), ("model_version = %s", model_version),
                        ("status = %s", status), ("started_at < %s", before)):
        if value is not None:
            where.append(cond)
            args.append(value)
    return conn.execute(f"select {COLUMNS} from job_runs where {' and '.join(where)} order by started_at desc limit %s",
                        (*args, limit)).fetchall()


def board(conn, product, first):
    """One row for every key whose as_of is on or after first, newest days first: the last attempt. Used by the console's per-day grid."""
    return conn.execute(
        "select distinct on (as_of, model_version) as_of, model_version, role, status, error_kind, error, attempt, "
        "started_at, finished_at, data_through "
        "from job_runs where product = %s and as_of >= %s "
        "order by as_of desc, model_version, attempt desc", (product, first)).fetchall()
