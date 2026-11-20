"""金样本的请求。比较的规则在 quantlab/products/grades/apidiff.py（接管线上时对着真服务也用它）：

状态码相同；ETag、X-Published-Seq、Content-Type 相同；正文去掉新服务约定新加的字段以后逐字节相同。
新加的字段（字段只加不减，M4 文档第 6 节）：
  /v1/models 的每个模型：product、model_file（迁移 010 加的列）
  /v1/runs、/v1/status 里的运行记录：code_version、data_version（迁移 005 加的列）
"""
from quantlab.products.grades.apidiff import differences, record, strip_added  # noqa: F401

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
