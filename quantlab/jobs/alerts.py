"""Alerts: print one error log line in the agreed format.

When triggered through the service's endpoints (/tasks/daily, /tasks/watchdog), the alerts sent during that request are also put in the return value (capture),
and when the GitHub Actions schedule sees an alert it marks that run failed, and GitHub emails Allen (.github/workflows/daily.yml).

There are only two kinds of alerts, both things that "need a human": ordinary failures do not alert: the pipeline retries itself every 30 minutes, and the deadline check alerts if a result file is still missing at the deadline.

    deadline            a live strategy still has no result file for the next trading day at the deadline (watchdog)
    data_check_failed   a blocking data check failed, the pipeline stopped at the data step
"""
import json
import sys
from contextlib import contextmanager
from contextvars import ContextVar

MARKER = "QUANTLAB_ALERT"
KINDS = ("deadline", "data_check_failed")
_captured: ContextVar[list | None] = ContextVar("quantlab_alerts", default=None)


def fire(kind: str, message: str) -> None:
    """Print one line of JSON to stdout: {"severity": "ERROR", "message": "QUANTLAB_ALERT <kind>: <detail>", "alert": kind}."""
    if kind not in KINDS:
        raise ValueError(f"unknown alert kind {kind!r}, must be one of {KINDS}")
    line = {"severity": "ERROR", "message": f"{MARKER} {kind}: {message}", "alert": kind}
    print(json.dumps(line, ensure_ascii=False), file=sys.stdout, flush=True)
    bucket = _captured.get()
    if bucket is not None:
        bucket.append({"alert": kind, "message": message})


@contextmanager
def capture():
    """Collect the alerts sent inside this block: with capture() as fired: ... afterwards fired is [{"alert", "message"}]."""
    fired: list = []
    token = _captured.set(fired)
    try:
        yield fired
    finally:
        _captured.reset(token)
