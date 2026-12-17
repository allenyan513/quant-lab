"""Experiment registry and run directories.

Every backtest or study has a run directory <data_root>/runs/<run_id>/ (run.json, evaluation.json...). The run directories are the
registry: there is no database (2026-12-14, before an experiments table). find, get and trials read the run.json files.

Usage in research:

    with experiments.study("single_feature", params={"feature": "roic", "horizon": 12}) as run:
        d = load_panel(run.store, horizons=(12,))
        ev = evaluate(d, d["roic"])
        run.save_evaluation(to_evaluation(ev))        # writes runs/<run_id>/evaluation.json, and summary is taken from it
        run.summary = {...}                           # you can also fill in the main numbers yourself

On exit it fills in the status and end time; an exception raised in the block is recorded as a failure (and still
propagates). On exit it uploads the run directory to the master copy (only when this machine's data directory is a copy of a
writable bucket, quantlab/data/mirror.py).

- Exploring, trial runs: study(..., register=False) marks run.json as a draft: trials() does not count it and it is not uploaded.
  Run it once for real when settled.
- If you write more into the run directory after exit (charts): run.upload() uploads again.
- Name a study by its direction with a prefix (e.g. short_ for the 7-day signal): studies are listed grouped by name.
"""
import json
import math
import secrets
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from quantlab.core.settings import Settings, load
from quantlab.data import mirror
from quantlab.data.store import Store

KINDS = ("backtest", "study", "live")
STATUSES = ("queued", "running", "completed", "failed")
COLUMNS = ("run_id, kind, name, params, code_version, data_version, place, status, execution, summary, error, "
           "started_at, finished_at, requested_by, progress")


def new_run_id(now: datetime | None = None) -> str:
    """<UTC time>-<6 random characters>, e.g. 20261118T233105-9f3a2c."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    return f"{now:%Y%m%dT%H%M%S}-{secrets.token_hex(3)}"


# -- the registry: the run directories --


def find(root: Path, kind: str | None = None, name: str | None = None, status: str | None = None,
         limit: int = 100) -> list[dict]:
    """Registered runs (drafts left out), newest first, filterable."""
    rows = [r for r in local_runs(root, name=name, kind=kind) if not r.get("draft")
            and (status is None or r.get("status") == status)]
    return rows[:limit]


def get(root: Path, run_id: str) -> dict | None:
    path = Path(root) / "runs" / run_id / "run.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def trials(root: Path, name: str) -> int:
    """How many different parameter combinations this name has tried (multiple testing: the more tried, the greater the
    chance of passing by luck)."""
    return len({json.dumps(r.get("params") or {}, sort_keys=True) for r in find(root, name=name, limit=10**9)})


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
    trial: int | None = None                     # how many parameter sets the same-named study has tried, this one included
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
          kind: str = "study", register: bool = True):
    """One study: create the run directory, write run.json; on exit fill in the status. See the module docstring.
    register=False: a draft (run.json says so; not counted by trials, not uploaded)."""
    if settings is None:
        settings = load()
    store = store or Store(settings.data_root)
    run_id = new_run_id()
    run_dir = store.root / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    meta = {"run_id": run_id, "kind": kind, "name": name, "params": params or {}, "start": None, "end": None,
            "code_version": settings.code_version, "data_version": store.version,
            "where": "local", "execution": None,                   # execution: kept in run.json, empty since Cloud Run Jobs are gone
            "status": "running", "started_at": _now(), "finished_at": None, "statistics": {}, "error": None,
            "draft": not register}
    _write(run_dir, meta)
    run = Run(run_id, name, meta["params"], store, run_dir, settings=settings if register else None)
    if register:
        run.trial = trials(store.root, name)
    try:
        yield run
    except BaseException as e:
        meta.update(status="failed", error=repr(e), finished_at=_now(), statistics=run.statistics,
                    summary=_jsonable(run.summary))
        _write(run_dir, meta)
        (run_dir / "log.txt").write_text("".join(traceback.format_exception(e)))
        if register:
            _upload(settings, run_dir)
        raise
    meta.update(status="completed", finished_at=_now(), statistics=run.statistics, summary=_jsonable(run.summary))
    _write(run_dir, meta)
    if register:
        _upload(settings, run_dir)


def local_runs(root: Path, name: str | None = None, kind: str | None = None) -> list[dict]:
    """run.json files in the local run directory, newest first (drafts included)."""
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
