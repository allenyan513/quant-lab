"""每行一个 JSON 对象打到标准输出：Cloud Logging 认 `severity` 和 `message`，其余的当作字段留着。"""
import json
import sys
from datetime import date, datetime


def _default(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return str(v)


def log(event, severity="INFO", **fields):
    print(json.dumps({"severity": severity, "message": event, **fields}, default=_default, ensure_ascii=False),
          file=sys.stdout, flush=True)
