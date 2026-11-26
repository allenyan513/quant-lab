"""The read-only data entry point: machines without a Google Cloud account (teammates' laptops) read the source of truth from here (Allen 2026-11-25).

    GET /files/<path>        download one file of the source of truth (forwarded chunk by chunk, not held whole in memory)
    GET /files?prefix=<dir>  list the files under a directory of the source of truth: {"names": [...]}

Needs `Authorization: Bearer <QCLAB_READ_TOKEN>` (or QCLAB_API_TOKEN). Read only: there is no write endpoint here,
and the local HttpRemote (quantlab/data/sync.py) also refuses all writes. So a machine whose source of truth is set to this entry point cannot change the online data with any command.

Only CURRENT and files under manifests/, core/, features/, models/, runs/ and results/ can be read; raw/ (raw FMP responses, large, not needed for research) is not served.
results/ holds the daily results of the strategies (quantlab/outputs.py): outside projects (sweetvaluelab) also read from here with the read-only token.
Source of truth: if the service has QUANTLAB_DATA_ORIGIN set (online it is gs://bucket) read that; if not (local development) read the local data directory.
"""
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from quantlab.data import sync

PREFIXES = ("manifests/", "core/", "features/", "models/", "runs/", "results/")


def allowed(rel: str) -> bool:
    """Whether this path may be read: CURRENT, or something under the directories above; .. and absolute paths are not allowed."""
    parts = PurePosixPath(rel).parts
    if not rel or rel.startswith("/") or ".." in parts or "\\" in rel:
        return False
    return rel == "CURRENT" or rel.startswith(PREFIXES)


def build(settings, remote: sync.Remote | None = None) -> APIRouter:
    """remote: the source of truth, tests pass their own; by default opened from settings (opened only when used)."""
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

    return router
