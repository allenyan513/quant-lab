"""告警：打一行约定格式的错误日志（docs/milestones/M5-cloud-ops.md 第 4 节）。

通过服务的接口（/tasks/daily、/tasks/watchdog）触发时，这次请求里发出的告警还会放进返回值（capture），
GitHub Actions 的定时看到有告警就把这次运行标成失败，GitHub 给 Allen 发邮件（.github/workflows/daily.yml）。

只有三种告警，都是"需要人介入"的事。普通的失败不告警：流水线每 30 分钟会自己重试，到点还没发布由截止检查告警。

    deadline            到点了主模型还没发布（watchdog）
    data_check_failed   阻断级的数据检查没通过，流水线停在数据这一步
    conflict            重跑得出了和已发布不同的内容（已发布的不改，要人查原因）
"""
import json
import sys
from contextlib import contextmanager
from contextvars import ContextVar

MARKER = "QUANTLAB_ALERT"
KINDS = ("deadline", "data_check_failed", "conflict")
_captured: ContextVar[list | None] = ContextVar("quantlab_alerts", default=None)


def fire(kind: str, message: str) -> None:
    """打一行 JSON 到标准输出：{"severity": "ERROR", "message": "QUANTLAB_ALERT <kind>: <说明>", "alert": kind}。"""
    if kind not in KINDS:
        raise ValueError(f"告警种类 {kind!r} 不对，只能是 {KINDS}")
    line = {"severity": "ERROR", "message": f"{MARKER} {kind}: {message}", "alert": kind}
    print(json.dumps(line, ensure_ascii=False), file=sys.stdout, flush=True)
    bucket = _captured.get()
    if bucket is not None:
        bucket.append({"alert": kind, "message": message})


@contextmanager
def capture():
    """收集这段代码里发出的告警：with capture() as fired: … 之后 fired 是 [{"alert", "message"}]。"""
    fired: list = []
    token = _captured.set(fired)
    try:
        yield fired
    finally:
        _captured.reset(token)
