"""告警：打一行约定格式的错误日志（docs/milestones/M5-cloud-ops.md 第 4 节）。

Cloud Monitoring 有一条基于日志的告警策略盯着 `QUANTLAB_ALERT`（deploy/alerts.sh），命中就发邮件给 Allen；
同一条告警 6 小时内不重复通知，所以这里不用自己去重。

只有三种告警，都是"需要人介入"的事。普通的失败不告警：流水线每 30 分钟会自己重试，到点还没发布由截止检查告警。

    deadline            到点了主模型还没发布（watchdog）
    data_check_failed   阻断级的数据检查没通过，流水线停在数据这一步
    conflict            重跑得出了和已发布不同的内容（已发布的不改，要人查原因）
"""
import json
import sys

MARKER = "QUANTLAB_ALERT"
KINDS = ("deadline", "data_check_failed", "conflict")


def fire(kind: str, message: str) -> None:
    """打一行 JSON 到标准输出：{"severity": "ERROR", "message": "QUANTLAB_ALERT <kind>: <说明>", "alert": kind}。"""
    if kind not in KINDS:
        raise ValueError(f"告警种类 {kind!r} 不对，只能是 {KINDS}")
    line = {"severity": "ERROR", "message": f"{MARKER} {kind}: {message}", "alert": kind}
    print(json.dumps(line, ensure_ascii=False), file=sys.stdout, flush=True)
