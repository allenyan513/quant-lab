"""The read-only data entry point: machines without a Google Cloud account (teammates' laptops) read the source of truth from here (Allen 2026-11-25).

    GET /files/<path>        download one file of the source of truth (forwarded chunk by chunk, not held whole in memory)
    GET /files?prefix=<dir>  list the files under a directory of the source of truth: {"names": [...]}
    PUT /files/runs/<run_id>/<file>   add one file of a run directory (2026-11-29): a laptop's backtest reaches the site this way, since
                             teammates have no bucket access. Only for a run_id already in experiments, at most MAX_PUT bytes, and write-once:
                             an existing file with other content is 409 (the same content again is fine, so a retried upload passes).

Needs `Authorization: Bearer <QUANTLAB_READ_TOKEN>` (or QUANTLAB_API_TOKEN). The one write is the PUT above, confined to runs/<a registered run>/:
the data itself (manifests, tables, models, daily results, paper accounts) cannot be changed from here, and HttpRemote (quantlab/data/sync.py) refuses every
other write. Allen 2026-11-29: every teammate has the read token (in their .env, from Allen), so any of them can add files to a run directory; accepted for now.

Only CURRENT and files under manifests/, core/, features/, models/, runs/, results/, paper/ and raw/ can be read. raw/ holds the archived
FMP and Ken French responses (~850 MB on 2026-12-04): served since 2026-12-04 so teammates can check "what did FMP say that day"
(`ql data pull --raw`); `ql data pull` without --raw still leaves it out.
results/ holds the daily results of the strategies (quantlab/live/outputs.py): anyone outside reads them from here with the read-only token.
Source of truth: if the service has QUANTLAB_DATA_ORIGIN set (online it is gs://bucket) read that; if not (local development) read the local data directory.
"""
import re
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from quantlab.data import sync

PREFIXES = ("manifests/", "core/", "features/", "models/", "runs/", "results/", "paper/", "raw/")
MAX_PUT = 30 * 1024 * 1024           # under Cloud Run's 32 MB request limit; the biggest run file (a day of insights) is under 1 MB
RUN_FILE = re.compile(r"^runs/([A-Za-z0-9][A-Za-z0-9_.-]{0,80})/[A-Za-z0-9_.-]+(/[A-Za-z0-9_. -]+)*$")


def allowed(rel: str) -> bool:
    """Whether this path may be read: CURRENT, or something under the directories above; .. and absolute paths are not allowed."""
    parts = PurePosixPath(rel).parts
    if not rel or rel.startswith("/") or ".." in parts or "\\" in rel:
        return False
    return rel == "CURRENT" or rel.startswith(PREFIXES)


def build(settings, remote: sync.Remote | None = None, connect=None) -> APIRouter:
    """remote: the source of truth, tests pass their own; by default opened from settings (opened only when used).
    connect: the database (the PUT checks the run is registered); without one the PUT answers 503."""
    router = APIRouter()
    cached: list[sync.Remote] = [remote] if remote is not None else []

    def origin() -> sync.Remote:
        if not cached:
            spec = settings.data_origin
            cached.append(sync.remote_of(spec) if spec else sync.LocalRemote(Path(settings.data_root)))
        return cached[0]

    @router.get("/files")
    def names(prefix: str = Query(...)):
        if not allowed(prefix):
            raise HTTPException(404, f"cannot list {prefix}")
        return {"names": origin().names(prefix)}

    @router.get("/files/{rel:path}")
    def read(rel: str):
        if not allowed(rel):
            raise HTTPException(404, f"not found: {rel}")
        chunks = origin().stream(rel)
        try:
            first = next(chunks)               # take the first chunk first: a missing file must return 404, which cannot wait until the response has started to find out
        except FileNotFoundError:
            raise HTTPException(404, f"not found: {rel}") from None
        except StopIteration:
            first = b""

        def body():
            yield first
            yield from chunks

        # No Content-Length: chunked transfer, and Cloud Run has no 32 MB limit for such responses. Integrity is checked by the sha256 in the manifest
        return StreamingResponse(body(), media_type="application/octet-stream")

    @router.put("/files/{rel:path}")
    async def put(rel: str, request: Request):
        m = RUN_FILE.match(rel)
        if not m or not allowed(rel):
            raise HTTPException(404, f"cannot write {rel}: only files of a run directory (runs/<run_id>/...)")
        if connect is None:
            raise HTTPException(503, "No database on this service: cannot check the run")
        size = int(request.headers.get("content-length") or 0)
        if size > MAX_PUT:
            raise HTTPException(413, f"{rel} is over {MAX_PUT // 2**20} MB")
        with connect() as conn:
            known = conn.execute("select 1 from experiments where run_id = %s", (m.group(1),)).fetchone()
        if not known:
            raise HTTPException(404, f"run {m.group(1)} is not registered: ql backtest records it before uploading")
        body = await request.body()
        if len(body) > MAX_PUT:
            raise HTTPException(413, f"{rel} is over {MAX_PUT // 2**20} MB")
        try:
            origin().write(rel, body, overwrite=False)
        except FileExistsError:
            raise HTTPException(409, f"{rel} already exists with other content: files of a run are written once") from None
        return {"written": rel, "bytes": len(body)}

    return router
