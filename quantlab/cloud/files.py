"""The results entry: readers of the strategies' daily result files (results/<strategy>/<date>.json, quantlab/live/outputs.py) fetch
them here (Allen 2026-11-25; narrowed to results/ on 2026-12-14, when QuantLab stopped handing out its data).

    GET /files/<path>        download one file under results/ (forwarded chunk by chunk, not held whole in memory)
    GET /files?prefix=<dir>  list the files under a directory of results/: {"names": [...]}

Needs `Authorization: Bearer <QUANTLAB_READ_TOKEN>` (or QUANTLAB_API_TOKEN). Nothing can be written here, and nothing else in the
data directory can be read: the tables and the archived FMP responses are FMP's data, which QuantLab may not pass on.
Source of truth: if the service has QUANTLAB_DATA_ORIGIN set (online it is gs://bucket) read that; if not, read the local data directory.
"""
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from quantlab.data import sync

PREFIXES = ("results/",)


def allowed(rel: str) -> bool:
    """Whether this path may be read: something under results/; .. and absolute paths are not allowed."""
    parts = PurePosixPath(rel).parts
    if not rel or rel.startswith("/") or ".." in parts or "\\" in rel:
        return False
    return rel.startswith(PREFIXES)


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
