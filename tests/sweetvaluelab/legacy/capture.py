"""Records the responses to REQUESTS from a running service:

    uv run python -m tests.grades.legacy.capture http://127.0.0.1:8765 > tests/grades/legacy/responses.json

The golden sample was recorded against the old service (legends/qc-lab, on a local database migrated to 004 with
seed.sql loaded, no token). Steps:

    1. create a database in a temporary local Postgres, apply the old project's sql/001-004, then psql -f seed.sql
    2. cd legends/qc-lab && PYTHONDONTWRITEBYTECODE=1 QCLAB_DATABASE_URL=<local db> .venv/bin/uvicorn qclab.api:app --port 8765
    3. run this command

"""
import json
import sys

import httpx

from .requests import CONDITIONAL, REQUESTS, record


def capture(base: str, headers: dict | None = None) -> dict:
    out = {}
    with httpx.Client(base_url=base, headers=headers or {}, timeout=30) as c:
        for path in REQUESTS:
            r = c.get(path)
            out[path] = record(r.status_code, r.headers, r.content)
        for path, _, _ in CONDITIONAL:
            etag = c.get(path).headers.get("etag")
            r = c.get(path, headers={"If-None-Match": etag})
            out[f"{path} If-None-Match"] = record(r.status_code, r.headers, r.content)
    return out


if __name__ == "__main__":
    json.dump(capture(sys.argv[1]), sys.stdout, ensure_ascii=False, indent=1)
