"""GET /api/jobs, /api/jobs/{id}: the long tasks the pages start (a backtest,
a factor study), run one at a time on a background thread - two at
once would hold the data in memory twice. The page asks every second how
its job is doing.

Jobs live in memory: restart `qf web` and the list is gone, but what a job
made is in runs/ and registry/ like anything the command line makes."""

from __future__ import annotations

import queue
import re
import secrets
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from fastapi import APIRouter, HTTPException, Request

from qf import paths

router = APIRouter()
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def code_stamp() -> float:
    """The newest modification time of qf/'s code."""
    return max(p.stat().st_mtime for p in (paths.ROOT / "qf").rglob("*.py"))


def check_period(start: str, end: str) -> None:
    """Dates as typed on the command line (YYYY-MM-DD): a registry version
    hashes the text, so the pages send it in that one form."""
    for k, v in (("start", start), ("end", end)):
        if not DAY.match(v):
            raise HTTPException(422, f"{k} is YYYY-MM-DD, not {v!r}")
    if start >= end:
        raise HTTPException(422, f"start {start} is not before end {end}")


def check_unchanged(app) -> None:
    """A job would run what this process loaded: refuse if qf/ was edited,
    the store updated or cap_reviews.csv edited by hand since (its code and
    its Data are the old ones), while the registry would record the new
    code and data versions."""
    if code_stamp() != app.state.code_stamp:
        raise HTTPException(409, "qf/ 的代码在 qf web 启动以后改过：重启 python -m qf web 再发起（--dev 会自动重启）")
    if app.state.data.store.version() != app.state.store_version:
        raise HTTPException(409, "数据仓库在 qf web 启动以后更新过：重启 python -m qf web 再发起")
    from qf.api.quality import reviews_stamp
    if reviews_stamp() != app.state.reviews_stamp:      # the data quality page refreshes its own writes
        raise HTTPException(409, "cap_reviews.csv 在 qf web 启动以后被手改过：重启 python -m qf web 再发起")


@dataclass
class Job:
    id: str
    kind: str
    params: dict
    command: str                            # the same thing on the command line
    status: str = "queued"                  # queued -> running -> done | failed
    created: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    started: str | None = None
    seconds: float | None = None            # running: so far; done / failed: in all
    result: dict | None = None
    error: str | None = None
    _t0: float = 0.0

    def view(self, ahead: int = 0) -> dict:
        out = {k: v for k, v in vars(self).items() if not k.startswith("_")}
        if self.status == "running":
            out["seconds"] = round(time.monotonic() - self._t0, 1)
        out["ahead"] = ahead
        return out


class Jobs:
    """A queue with one worker thread (a daemon: Ctrl-C does not wait for it)."""

    def busy(self) -> bool:
        """A job queued or running (it holds the Data it started with)."""
        return any(j.status in ("queued", "running") for j in self._jobs.values())

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._todo: queue.Queue[tuple[Job, Callable[[], dict]]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()

    def submit(self, kind: str, params: dict, command: str, work: Callable[[], dict]) -> Job:
        job = Job(id=f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}", kind=kind, params=params, command=command)
        with self._lock:
            self._jobs[job.id] = job
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, name="qf-jobs", daemon=True)
                self._worker.start()
        self._todo.put((job, work))
        return job

    def _run(self) -> None:
        while True:
            job, work = self._todo.get()
            job.status, job.started, job._t0 = "running", datetime.now().isoformat(timespec="seconds"), time.monotonic()
            try:
                job.result = work()
                job.status = "done"
            except Exception:
                job.error = traceback.format_exc()
                job.status = "failed"
            job.seconds = round(time.monotonic() - job._t0, 1)

    def view(self, job: Job) -> dict:
        """The job, and how many jobs run before it."""
        ahead = 0
        if job.status == "queued":
            queued = sorted((j for j in self._jobs.values() if j.status == "queued"), key=lambda j: j.id)
            ahead = queued.index(job) + sum(1 for j in self._jobs.values() if j.status == "running")
        return job.view(ahead)

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def all(self) -> list[Job]:
        return sorted(self._jobs.values(), key=lambda j: j.id, reverse=True)

    def wait(self, job_id: str, timeout: float = 600) -> Job:
        """Tests: block until the job has finished."""
        end = time.monotonic() + timeout
        job = self._jobs[job_id]
        while job.status in ("queued", "running"):
            if time.monotonic() > end:
                raise TimeoutError(f"job {job_id} still {job.status} after {timeout}s")
            time.sleep(0.05)
        return job


@router.get("/jobs")
def list_jobs(request: Request) -> list[dict]:
    jobs: Jobs = request.app.state.jobs
    return [jobs.view(j) for j in jobs.all()]


@router.get("/jobs/{job_id}")
def get_job(job_id: str, request: Request) -> dict:
    jobs: Jobs = request.app.state.jobs
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(404, f"no job {job_id!r} (jobs are kept until qf web restarts)")
    return jobs.view(job)
