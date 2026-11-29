"""Experiment registry and run directories.

Every backtest or study has a run directory <data_root>/runs/<run_id>/ (run.json, evaluation.json...). With a database
configured,
one more row goes into the experiments table; the console list and "which attempt is this" both rely on it. Without a
database only the local directory is kept, no error.

Usage in research:

    with experiments.study("single_factor", params={"factor": "roic", "horizon": 12}) as run:
        d = load_panel(run.store, horizons=(12,))
        ev = evaluate(d, d["roic"])
        run.save_evaluation(to_evaluation(ev))        # writes runs/<run_id>/evaluation.json, and summary is taken from it
        run.summary = {...}                           # you can also fill in the main numbers yourself

On exit it fills in the status and end time; an exception raised in the block is recorded as a failure (and still
propagates). On exit it uploads the run directory to the bucket (when this machine holds a copy of the bucket).

- Exploring, trial runs: study(..., register=False) only writes the local run directory; nothing goes into the database
  or the bucket, and the console cannot see it. Run it once for real when settled.
- Database unreachable (offline, Neon wake-up failed): one warning, the study finishes as usual, it is just not
  registered this time.
- If you write more into the run directory after exit (charts): run.upload() uploads again.
- Name a study by its direction with a prefix (e.g. short_ for the 7-day signal): the console groups studies by name.

Table read/write functions: record_start, record_finish, find, get, trials; for cloud runs claim, record_progress, active, expire.
"""
import json
import math
import secrets
import traceback
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from psycopg.types.json import Jsonb

from quantlab.core.settings import Settings
from quantlab.data.store import Store

KINDS = ("backtest", "study", "live")
STATUSES = ("queued", "running", "completed", "failed")
COLUMNS = ("run_id, kind, name, params, code_version, data_version, place, status, execution, summary, error, "
           "started_at, finished_at, requested_by, progress")
CLOUD_LIMIT_MINUTES = 60                 # a cloud run still queued or running after this long is marked failed (the runner's request timeout is 60 minutes)


def new_run_id(now: datetime | None = None) -> str:
    """<UTC time>-<6 random characters>, e.g. 20261118T233105-9f3a2c."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    return f"{now:%Y%m%dT%H%M%S}-{secrets.token_hex(3)}"


# -- table read/write --


def record_start(conn, run: dict) -> None:
    """Register a run. run is the content of run.json (at least run_id, kind, name, code_version, where, status).
    Registering the same run_id again updates the status and parameters (this happens when a backtest goes from queued
    to running)."""
    if run["kind"] not in KINDS:
        raise ValueError(f"kind={run['kind']!r}: must be one of {KINDS}")
    status = run.get("status") or "running"
    if status not in STATUSES:
        raise ValueError(f"status={status!r}: must be one of {STATUSES}")
    conn.execute(
        "insert into experiments (run_id, kind, name, params, code_version, data_version, place, status, execution, "
        "started_at, requested_by) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, coalesce(%s::timestamptz, now()), %s) "
        "on conflict (run_id) do update set status = excluded.status, params = excluded.params, "
        "data_version = coalesce(excluded.data_version, experiments.data_version), "
        "execution = coalesce(excluded.execution, experiments.execution)",
        (run["run_id"], run["kind"], run["name"], Jsonb(run.get("params") or {}), run["code_version"],
         run.get("data_version"), run.get("where") or "local", status, run.get("execution"), run.get("started_at"),
         run.get("requested_by")))


def record_finish(conn, run_id: str, status: str, summary: dict | None = None, error: str | None = None) -> None:
    """A run is finished: completed or failed, with the main numbers or the error."""
    if status not in ("completed", "failed"):
        raise ValueError(f"status={status!r}: a finished run must be completed or failed")
    conn.execute("update experiments set status = %s, summary = %s, error = %s, finished_at = now() where run_id = %s",
                 (status, None if summary is None else Jsonb(summary), None if error is None else str(error)[:4000],
                  run_id))


def claim(conn, run_id: str) -> dict | None:
    """A cloud run: move it from queued to running and return its row; None if it is not queued (already taken, or unknown).
    The runner calls this first, so a run is never executed twice."""
    return conn.execute(f"update experiments set status = 'running', started_at = now() where run_id = %s and status = 'queued' "
                        f"returning {COLUMNS}", (run_id,)).fetchone()


def record_progress(conn, run_id: str, progress: dict) -> None:
    """How far a running backtest has got: {"day": "2017-03-01", "done": 1820, "total": 4230}."""
    conn.execute("update experiments set progress = %s where run_id = %s and status = 'running'", (Jsonb(progress), run_id))


def active(conn, requested_by: str | None = None) -> int:
    """Cloud runs still queued or running (one person's when requested_by is given)."""
    sql = "select count(*)::int as n from experiments where place = 'cloud' and status in ('queued', 'running')"
    args: tuple = ()
    if requested_by is not None:
        sql += " and requested_by = %s"
        args = (requested_by,)
    return conn.execute(sql, args).fetchone()["n"]


def expire(conn, minutes: int = CLOUD_LIMIT_MINUTES) -> int:
    """Cloud runs that stayed queued or running too long (the runner was stopped at its timeout, or never answered): mark them failed.
    Returns how many."""
    return conn.execute(
        "update experiments set status = 'failed', finished_at = now(), "
        "error = coalesce(error, 'Timed out: the cloud runner did not finish within ' || %s || ' minutes') "
        "where place = 'cloud' and status in ('queued', 'running') and started_at < now() - make_interval(mins => %s)",
        (str(minutes), minutes)).rowcount


def find(conn, kind: str | None = None, name: str | None = None, status: str | None = None, limit: int = 100,
         before: datetime | None = None) -> list[dict]:
    """Registered runs, newest first, filterable; before = the started_at used for paging."""
    where, args = [], []
    for cond, value in (("kind = %s", kind), ("name = %s", name), ("status = %s", status), ("started_at < %s", before)):
        if value is not None:
            where.append(cond)
            args.append(value)
    sql = f"select {COLUMNS} from experiments"
    if where:
        sql += " where " + " and ".join(where)
    return conn.execute(sql + " order by started_at desc limit %s", (*args, limit)).fetchall()


def get(conn, run_id: str) -> dict | None:
    return conn.execute(f"select {COLUMNS} from experiments where run_id = %s", (run_id,)).fetchone()


def trials(conn, name: str) -> int:
    """How many different parameter combinations this name has tried (multiple testing: the more tried, the greater the
    chance of passing by luck)."""
    return conn.execute("select count(distinct params) as n from experiments where name = %s", (name,)).fetchone()["n"]


# -- one study --


@dataclass
class Run:
    run_id: str
    name: str
    params: dict
    store: Store
    run_dir: Path
    summary: dict | None = None
    statistics: dict = field(default_factory=dict)
    trial: int | None = None                     # which parameter set of the same-named study this is (known only with a database configured)
    settings: Settings | None = None

    def upload(self) -> None:
        """Upload the run directory to the bucket again (use when charts or files were written after leaving the with
        block)."""
        _upload(self.settings, self.run_dir)

    def save_evaluation(self, evaluation: dict) -> Path:
        """Write evaluation.json; if summary is not filled in, use its summary."""
        path = self.run_dir / "evaluation.json"
        path.write_text(json.dumps(_jsonable(evaluation), ensure_ascii=False, allow_nan=False))
        if self.summary is None:
            self.summary = evaluation.get("summary")
        return path


@contextmanager
def study(name: str, params: dict | None = None, *, store: Store | None = None, settings: Settings | None = None,
          connect: Callable | None = None, kind: str = "study", register: bool = True):
    """One study: create the run directory, write run.json, register; on exit fill in the status. See the module
    docstring.
    connect: () -> a context manager for the database connection; by default from settings.database_url, no registration
    if not set.
    register=False: draft, only writes the local run directory (not the database, not the bucket)."""
    if settings is None:
        from quantlab.core.settings import load
        settings = load()
    store = store or Store(settings.data_root)
    if not register:
        connect = None
    elif connect is None and settings.database_url:
        from quantlab.core import db
        url = settings.database_url

        def connect():
            return db.connect(url)
    run_id = new_run_id()
    run_dir = store.root / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    meta = {"run_id": run_id, "kind": kind, "name": name, "params": params or {}, "start": None, "end": None,
            "code_version": settings.code_version, "data_version": store.version,
            "where": "cloud" if settings.execution else "local", "execution": settings.execution,
            "status": "running", "started_at": _now(), "finished_at": None, "statistics": {}, "error": None}
    _write(run_dir, meta)
    run = Run(run_id, name, meta["params"], store, run_dir, settings=settings if register else None)
    if connect is not None:
        try:
            with connect() as conn:
                record_start(conn, meta)
                run.trial = trials(conn, name)
        except Exception as e:  # noqa: BLE001 -- an unreachable database does not block research: not registered this time, finishes as usual
            print(f"Study not registered in the database ({type(e).__name__}: {str(e)[:120]}): it still runs, but the console will not show it")
            connect = None
    try:
        yield run
    except BaseException as e:
        meta.update(status="failed", error=repr(e), finished_at=_now(), statistics=run.statistics,
                    summary=_jsonable(run.summary))
        _write(run_dir, meta)
        (run_dir / "log.txt").write_text("".join(traceback.format_exception(e)))
        _finish(connect, run_id, "failed", _jsonable(run.summary), repr(e))
        if register:
            _upload(settings, run_dir)
        raise
    meta.update(status="completed", finished_at=_now(), statistics=run.statistics, summary=_jsonable(run.summary))
    _write(run_dir, meta)
    _finish(connect, run_id, "completed", _jsonable(run.summary))
    if register:
        _upload(settings, run_dir)


def _finish(connect, run_id, status, summary, error=None) -> None:
    """Final registration. If the database is unreachable only warn, and never mask the real exception from the
    study."""
    if connect is None:
        return
    try:
        with connect() as conn:
            record_finish(conn, run_id, status, summary, error)
    except Exception as e:  # noqa: BLE001
        print(f"Study result not saved to the database ({type(e).__name__}: {str(e)[:120]}): the console will keep showing it as running")


def local_runs(root: Path, name: str | None = None, kind: str | None = None) -> list[dict]:
    """run.json files in the local run directory, newest first. ql study list uses this when no database is
    configured."""
    out = []
    for path in sorted((Path(root) / "runs").glob("*/run.json"), reverse=True):
        try:
            meta = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if (name is None or meta.get("name") == name) and (kind is None or meta.get("kind") == kind):
            out.append(meta)
    return out


def _upload(settings, run_dir: Path) -> None:
    if settings is None:
        return
    """When this machine's data directory is a copy of the bucket, upload this run's files to the master copy (the
    console detail page reads from the bucket). If the upload fails only warn, it is not a study failure."""
    from quantlab.data import mirror
    try:
        mirror.upload(settings, run_dir, log=lambda *_: None)
    except Exception as e:  # noqa: BLE001
        print(f"Study files not uploaded to the source of truth ({type(e).__name__}: {e}). Rerun the study later, or upload {run_dir} by hand")


def _write(run_dir: Path, meta: dict) -> None:
    (run_dir / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str))


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _jsonable(v):
    """What can go into JSON: numpy numbers become Python numbers, missing values and infinities become None."""
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_jsonable(x) for x in v]
    if hasattr(v, "item") and not isinstance(v, str | bytes):
        v = v.item()
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if v is None or isinstance(v, bool | int | float | str):
        return v
    return str(v)
