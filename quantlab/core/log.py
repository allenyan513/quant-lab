"""One JSON object per line to stdout: Cloud Logging recognizes `severity` and `message` and keeps the rest as fields."""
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
