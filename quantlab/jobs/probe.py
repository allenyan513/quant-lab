"""在真实的桶上验证读和写（M5 文档 6.1；集成 I1 的验收）：python -m quantlab.jobs probe [--write]

读：DuckDB 通过挂载的目录读最近 days 天的 prices_daily 的两列，记用时。慢到不能接受（比如超过 30 秒）就换方案：
DuckDB 用它自己的 GCS 扩展直接读，不走挂载。

写（--write）：在数据目录下新建一个只给这次验证用的小数据目录 _probe/<时刻>/，走一遍
初始化 → 提交 → 从挂载的目录读回来 → 两个事务抢着提交（后一个应该是 StoreConflict）→ 回退。
不碰正式的数据（正式的 CURRENT、core/、features/ 都不写）。用完可以删：gcloud storage rm -r gs://<桶>/_probe
"""
import json
import time
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from quantlab.contracts.errors import StoreConflict
from quantlab.data.store import Store

from . import gcs


def run(settings, *, write: bool = False, days: int = 365, writer=None) -> dict:
    writer = writer or gcs.install(settings)
    root = settings.data_root
    out: dict = {"bucket": settings.data_bucket, "data_root": str(root)}

    t0 = time.monotonic()
    store = Store(root, writer.current() if writer else None)
    first = date.today() - timedelta(days=days)
    df = store.sql("select sid, close from prices_daily where date >= ?", [first])
    out["read"] = {"version": store.version, "rows": len(df), "days": days,
                   "seconds": round(time.monotonic() - t0, 1)}

    if write:
        out["write"] = _write_checks(root / "_probe" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"), writer)
    out["ok"] = all(v for k, v in out.get("write", {}).items() if k.endswith("_ok"))
    return out


def _write_checks(probe_root, writer) -> dict:
    r: dict = {"root": str(probe_root)}
    t0 = time.monotonic()
    s0 = Store.init(probe_root)
    r["init_ok"] = s0.version == (writer.current(probe_root) if writer else s0.version)

    txn = Store(probe_root).begin("probe：提交")
    txn.write("calendar", pd.DataFrame({"date": pd.to_datetime(["2024-01-02", "2024-01-03"]), "is_half_day": False}))
    v1 = txn.commit()
    seen = Store(probe_root)                                          # 走挂载的目录读 CURRENT：刚写的看得见吗
    r["commit_ok"] = seen.version == v1 and len(seen.read("calendar")) == 2
    r["mount_sees_new_current"] = seen.version == v1

    a, b = Store(probe_root, v1).begin("probe：a"), Store(probe_root, v1).begin("probe：b")
    a.write("calendar", pd.DataFrame({"date": pd.to_datetime(["2024-01-04"]), "is_half_day": False}))
    b.write("calendar", pd.DataFrame({"date": pd.to_datetime(["2024-01-05"]), "is_half_day": False}))
    va = a.commit()
    try:
        b.commit()
        r["conflict_ok"] = False
    except StoreConflict:
        r["conflict_ok"] = True

    Store.rollback(probe_root, v1)
    after = writer.current(probe_root) if writer else Store(probe_root).version
    r["rollback_ok"] = after == v1 and va != v1
    r["seconds"] = round(time.monotonic() - t0, 1)
    return r


def main(args, settings) -> int:
    out = run(settings, write=args.write, days=args.days)
    print(json.dumps({"severity": "INFO" if out["ok"] else "ERROR", "message": "jobs.probe", **out},
                     ensure_ascii=False, default=str), flush=True)
    return 0 if out["ok"] else 1
