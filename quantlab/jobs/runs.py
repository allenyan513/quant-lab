"""Run records of the daily pipeline: one JSON file per day, jobs/runs/<day>.json beside the data (quantlab/data/notes.py).
2026-12-14, replacing the Postgres table job_runs (QuantLab keeps no database).

States: running (start) -> succeeded (succeed) / failed (fail, or close_abandoned for a process that died).

Values of product: data (data update), features (feature build), and one per live strategy (its id, e.g. long_12m: the results
step of the daily pipeline, model_version = the strategy's version). data and features have model_version "-".
day: the data day for data, the grading day for the others (the file the record goes in).

Only the daily pipeline writes, holding the pipeline lock (quantlab/data/lock.py), so a file has one writer at a time.
"""
import uuid
from datetime import UTC, date, datetime

from quantlab.data import notes

FIELDS = ("data_through", "data_version")
ABANDONED = "abandoned: the process stopped before it finished this record (instance stopped or request cut off)"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class RunBook:
    """The run records, read and written through notes (the master copy when there is one). Each day's file is read once
    and then kept in memory: only this process writes while it holds the lock."""

    def __init__(self, settings):
        self.settings = settings
        self._days: dict[str, list[dict]] = {}
        self._where: dict[str, str] = {}               # run_id -> day

    def _rel(self, day: str) -> str:
        return f"jobs/runs/{day}.json"

    def _load(self, day) -> list[dict]:
        day = str(day)
        if day not in self._days:
            self._days[day] = notes.read_json(self.settings, self._rel(day), default=[])
            for r in self._days[day]:
                self._where[r["run_id"]] = day
        return self._days[day]

    def _save(self, day: str) -> None:
        notes.write_json(self.settings, self._rel(day), self._days[day])

    def _find(self, run_id) -> tuple[str, dict]:
        day = self._where[str(run_id)]
        return day, next(r for r in self._days[day] if r["run_id"] == str(run_id))

    def start(self, product: str, day: date, model_version: str, *, code_version: str,
              data_version: str | None = None) -> tuple[str, int]:
        """Create a running record. The attempt number continues from earlier attempts with the same key
        (product, day, model_version). Returns (run_id, attempt number)."""
        rows = self._load(day)
        attempt = 1 + sum(1 for r in rows if r["product"] == product and r["model_version"] == model_version)
        run_id = str(uuid.uuid4())
        rows.append({"run_id": run_id, "product": product, "as_of": str(day), "model_version": model_version,
                     "status": "running", "attempt": attempt, "started_at": _now(), "finished_at": None,
                     "error_kind": None, "error": None, "data_through": None, "code_version": code_version,
                     "data_version": data_version})
        self._where[run_id] = str(day)
        self._save(str(day))
        return run_id, attempt

    def note(self, run_id, **fields) -> None:
        """Record facts learned along the way on this record (data version, data through)."""
        bad = set(fields) - set(FIELDS)
        if bad:
            raise ValueError(f"not run record fields: {sorted(bad)}")
        day, r = self._find(run_id)
        r.update({k: (str(v) if v is not None else None) for k, v in fields.items()})
        self._save(day)

    def fail(self, run_id, error_kind: str | None = None, error=None) -> None:
        """Mark a run as failed (succeed() is the other way out). The error is cut to 4000 characters."""
        day, r = self._find(run_id)
        r.update(status="failed", error_kind=error_kind, error=None if error is None else str(error)[:4000],
                 finished_at=_now())
        self._save(day)

    def succeed(self, run_id) -> None:
        day, r = self._find(run_id)
        r.update(status="succeeded", finished_at=_now())
        self._save(day)

    def close_abandoned(self, *days) -> list[dict]:
        """Mark every running record of these days as failed (internal), finished_at left empty. Call only while holding the
        pipeline lock: every record is started under it, so a running one means its process died. Returns the records closed."""
        closed = []
        for day in days:
            rows = self._load(day)
            hit = [r for r in rows if r["status"] == "running"]
            for r in hit:
                r.update(status="failed", error_kind="internal", error=ABANDONED)
            if hit:
                self._save(str(day))
            closed += hit
        return closed

    def last_run(self, product: str, day: date, model_version: str) -> dict | None:
        """The most recent run of a key, whatever its state; None if there is none."""
        rows = [r for r in self._load(day) if r["product"] == product and r["model_version"] == model_version]
        return max(rows, key=lambda r: r["attempt"]) if rows else None

    def failures(self, product: str, day: date, error_kind: str) -> int:
        """How many runs of product on this day failed with this kind."""
        return sum(1 for r in self._load(day) if r["product"] == product and r["error_kind"] == error_kind)

    def day(self, day: date) -> list[dict]:
        """Every record of the day, oldest first."""
        return list(self._load(day))
