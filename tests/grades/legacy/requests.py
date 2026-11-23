"""金样本的请求和比较的规则。

状态码相同；ETag、X-Published-Seq、Content-Type 相同；正文去掉新服务约定新加的字段以后逐字节相同。
新加的字段（字段只加不减）：
  /v1/models 的每个模型：product、model_file（迁移 010 加的列）
  /v1/runs、/v1/status 里的运行记录：code_version、data_version（迁移 005 加的列）
"""
import json

HEADERS = ("etag", "x-published-seq", "content-type")
ADDED_MODEL_FIELDS = ("product", "model_file")
ADDED_RUN_FIELDS = ("code_version", "data_version")


def record(status, headers, body: bytes) -> dict:
    """一次返回里要比的部分。"""
    return {"status": status, "headers": {h: headers.get(h) for h in HEADERS}, "body": body.decode()}


def strip_added(path: str, text: str) -> str:
    """去掉新服务新加的字段，按原来的键顺序重新写成紧凑的 JSON；不是 JSON 的原样返回。"""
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
    """新旧两次返回的差别；空 = 一样。"""
    out = []
    if old["status"] != new["status"]:
        out.append(f"状态码 {old['status']} → {new['status']}")
    for h in HEADERS:
        if old["headers"].get(h) != new["headers"].get(h):
            out.append(f"{h}: {old['headers'].get(h)!r} → {new['headers'].get(h)!r}")
    if old["body"] != new["body"] and strip_added(path, old["body"]) != strip_added(path, new["body"]):
        out.append(f"正文不同：\n  旧 {old['body'][:300]}\n  新 {new['body'][:300]}")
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

# 带请求头的：ETag 对上了是 304
CONDITIONAL = [("/v1/grades/2026-11-03/v1", "2026-11-03", "v1"), ("/v1/grades/latest", "2026-11-12", "v2")]
