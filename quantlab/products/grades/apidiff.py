"""新旧两个服务对同一批 /v1 请求的返回逐个比（M4 验收："除新增的字段外逐字节相同"）。

接管线上时用：旧服务（线上地址）和新版本（Cloud Run 不接流量的 next 地址，或者对着线上库副本起的本地服务）
各发一遍同样的请求。两边读的是同一个库，所以返回应该一样。只发 GET，不改任何东西。

    ql grades api-diff --old https://api-qc-lab-….run.app --new https://next---api-qc-lab-….run.app

规则：状态码相同；ETag、X-Published-Seq、Content-Type 相同；正文去掉新服务约定新加的字段以后逐字节相同。
新加的字段（字段只加不减，M4 文档第 6 节）：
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


def live_requests(client, recent: int = 6) -> list[str]:
    """对着真服务要发的请求：从旧服务的 /v1/feed 找出最近发布的几次，再加上各个接口的典型调用。"""
    feed = client.get("/v1/feed", params={"after": 0, "limit": 500}).json()["items"]
    while feed and len(feed) % 500 == 0:
        more = client.get("/v1/feed", params={"after": feed[-1]["seq"], "limit": 500}).json()["items"]
        if not more:
            break
        feed += more
    last = feed[-recent:]
    seq = feed[-1]["seq"] if feed else 0
    days = sorted({i["as_of"] for i in feed})[-3:]
    paths = ["/health", "/v1/feed?after=0&limit=5", f"/v1/feed?after={max(seq - 3, 0)}", "/v1/feed?role=primary",
             "/v1/feed?role=primary,shadow,test", "/v1/grades/latest", "/v1/grades/latest?role=shadow", "/v1/models",
             "/v1/runs?limit=50", "/v1/runs?status=failed&limit=20", "/v1/tickers/AAPL", "/v1/tickers/BRK.B",
             "/v1/tickers/MSFT?limit=5", "/v1/feed?role=boss", "/v1/grades/2000-01-03/v1"]
    paths += [f"/v1/grades/{i['as_of']}/{i['model_version']}" for i in last]
    paths += [f"/v1/status?as_of={d}" for d in days]
    return paths


def compare_clients(old, new, paths: list[str] | None = None) -> dict[str, list[str]]:
    """old、new：两个 httpx.Client（测试里是 TestClient）。返回 {请求: 差别}，只列有差别的；paths 默认 live_requests。"""
    paths = paths or live_requests(old)
    out = {}
    for path in paths:
        a, b = old.get(path), new.get(path)
        diff = differences(path, record(a.status_code, a.headers, a.content), record(b.status_code, b.headers, b.content))
        if diff:
            out[path] = diff
    return {"checked": len(paths), "differences": out}


def run(old_base: str, new_base: str, token: str | None, paths: list[str] | None = None) -> dict:
    """对着两个地址各发一遍。token 两边共用（同一个 QCLAB_API_TOKEN）。"""
    import httpx
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with httpx.Client(base_url=old_base, headers=headers, timeout=60) as old, \
            httpx.Client(base_url=new_base, headers=headers, timeout=60) as new:
        return compare_clients(old, new, paths)
