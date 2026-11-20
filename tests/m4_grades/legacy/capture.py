"""对着一个正在跑的服务录下 REQUESTS 的返回值：

    uv run python -m tests.m4_grades.legacy.capture http://127.0.0.1:8765 > tests/m4_grades/legacy/responses.json

录金样本时对着的是旧服务（legends/qc-lab，迁移到 004、装了 seed.sql 的本机库，不配令牌），做法：

    1. 本机临时 Postgres 里建库，用旧项目的 sql/001–004 迁移，再 psql -f seed.sql
    2. cd legends/qc-lab && PYTHONDONTWRITEBYTECODE=1 QCLAB_DATABASE_URL=<本机库> .venv/bin/uvicorn qclab.api:app --port 8765
    3. 跑本命令

接管线上前也可以对着两个真服务各录一份再比（ql grades api-diff 做的就是这件事）。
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
