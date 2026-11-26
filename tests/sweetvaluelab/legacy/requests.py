"""Golden sample requests and comparison rules.

Same status code; same ETag, X-Published-Seq and Content-Type; bodies identical byte for byte once the fields the new
service agreed to add are removed. Added fields (fields are only added, never removed):
  each model in /v1/models: product, model_file (columns added in migration 010)
  run records in /v1/runs and /v1/status: code_version, data_version (columns added in migration 005)
"""
import json

HEADERS = ("etag", "x-published-seq", "content-type")
ADDED_MODEL_FIELDS = ("product", "model_file")
ADDED_RUN_FIELDS = ("code_version", "data_version")


def record(status, headers, body: bytes) -> dict:
    """The parts of one response that are compared."""
    return {"status": status, "headers": {h: headers.get(h) for h in HEADERS}, "body": body.decode()}


def strip_added(path: str, text: str) -> str:
    """Drop the fields the new service added and rewrite as compact JSON in the original key order; non-JSON is returned
    unchanged."""
    try:
        obj = json.loads(text)
    except ValueError:
        return text
    if path.startswith("/v1/models") and isinstance(obj, dict) and "models" in obj:
        for m in obj["models"]:
            for k in ADDED_MODEL_FIELDS:
                m.pop(k, None)
    if path.startswith("/v1/runs") and isinstance(obj, dict) and "runs" in obj:
        for r in obj["runs"]:
            for k in ADDED_RUN_FIELDS:
                r.pop(k, None)
    if path.startswith("/v1/status") and isinstance(obj, dict) and isinstance(obj.get("run"), dict):
        for k in ADDED_RUN_FIELDS:
            obj["run"].pop(k, None)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def differences(path: str, old: dict, new: dict) -> list[str]:
    """Differences between the old and new response; empty = the same."""
    out = []
    if old["status"] != new["status"]:
        out.append(f"status {old['status']} -> {new['status']}")
    for h in HEADERS:
        if old["headers"].get(h) != new["headers"].get(h):
            out.append(f"{h}: {old['headers'].get(h)!r} -> {new['headers'].get(h)!r}")
    if old["body"] != new["body"] and strip_added(path, old["body"]) != strip_added(path, new["body"]):
        out.append(f"body differs:\n  old {old['body'][:300]}\n  new {new['body'][:300]}")
    return out


PUBLISHED = [("2026-11-02", "v1"), ("2026-11-02", "v2"), ("2026-11-03", "v1"), ("2026-11-03", "v2"), ("2026-11-04", "v1"),
             ("2026-11-04", "v2"), ("2026-11-05", "v2"), ("2026-11-05", "v1"), ("2026-11-10", "v2"), ("2026-11-10", "v1"),
             ("2026-11-10", "v3"), ("2026-11-11", "v2"), ("2026-11-11", "v3"), ("2026-11-12", "v2-test"), ("2026-11-12", "v2")]

REQUESTS = [
    "/health",
    "/v1/feed", "/v1/feed?after=0&limit=5", "/v1/feed?after=3", "/v1/feed?limit=500", "/v1/feed?after=99",
    "/v1/feed?role=primary", "/v1/feed?role=test", "/v1/feed?role=primary,shadow,test", "/v1/feed?role=%20shadow%20,",
    "/v1/feed?role=boss", "/v1/feed?limit=0", "/v1/feed?limit=501", "/v1/feed?after=x",
    "/v1/grades/latest", "/v1/grades/latest?role=shadow", "/v1/grades/latest?role=test", "/v1/grades/latest?role=boss",
    *[f"/v1/grades/{d}/{v}" for d, v in PUBLISHED],
    "/v1/grades/2026-11-13/v2", "/v1/grades/2026-11-05/v3", "/v1/grades/2026-13-01/v1", "/v1/grades/2026-11-12/v2-TEST",
    "/v1/models",
    "/v1/runs", "/v1/runs?from=2026-11-10", "/v1/runs?to=2026-11-04", "/v1/runs?from=2026-11-04&to=2026-11-05",
    "/v1/runs?model_version=v3", "/v1/runs?status=failed", "/v1/runs?status=conflict", "/v1/runs?limit=3",
    "/v1/runs?limit=3&before=2026-11-11T21:00:00%2B00:00", "/v1/runs?limit=0", "/v1/runs?from=nope",
    "/v1/tickers/T01", "/v1/tickers/brk.b", "/v1/tickers/BRK.B?model_version=v2", "/v1/tickers/T05?from=2026-11-04&to=2026-11-10",
    "/v1/tickers/T05?limit=2", "/v1/tickers/ZZZ", "/v1/tickers/NOPE", "/v1/tickers/T01?limit=0",
    *[f"/v1/status?as_of={d}" for d in ("2026-10-29", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-11", "2026-11-12",
                                         "2026-11-13", "2026-11-14", "2026-11-15", "2026-11-16", "2026-11-17", "2026-11-26")],
    "/v1/status?as_of=nope",
    "/nope", "/v1", "/tasks/grades",
]

# with a request header: 304 when the ETag matches
CONDITIONAL = [("/v1/grades/2026-11-03/v1", "2026-11-03", "v1"), ("/v1/grades/latest", "2026-11-12", "v2")]
