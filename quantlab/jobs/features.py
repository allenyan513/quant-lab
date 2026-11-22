"""在服务端回补因子表（POST /tasks/features；GitHub Actions 的 daily 里选 features，一次一年）。

    backfill(settings, connect, first, last, names=None)   回补 [first, last] 的每日网格（月初那天顺带写月度网格）

在服务上算、直接写进桶，本机只是之后自动对齐（Allen 2026-11-22：回补在服务端做，不在笔记本上算、再从家里往桶里传几个 GB）。

为什么先把数据拷到容器里：服务挂的桶关了缓存，每次读都要重新从存储取；算一天的因子要读好几次日线，
直接在挂载的目录上算一天要一分多钟。所以先把算因子要用的表（core 层，约 600 MB）按清单拷到容器的 /tmp，
在拷贝上算，只有最后写因子表时才碰桶。拷贝按文件名跳过已有的，同一个容器接着跑下一年时只拷新增的文件。

拿着每日流水线的锁：拿不到（流水线正在跑）就返回 busy，调用方过一会儿再试。一次最多一年多一点（请求超时 60 分钟）。
"""
import tempfile
import time
from datetime import date
from pathlib import Path

from quantlab.contracts.schemas import TABLES
from quantlab.core.db import advisory_lock
from quantlab.core.log import log
from quantlab.data import calendar as cal
from quantlab.data.store import Store

from . import gcs

MAX_DAYS = 400                    # 一次请求最多回补的日历天数：一年约 10 分钟，留足 60 分钟的请求超时
WORK = Path(tempfile.gettempdir()) / "quantlab-work"


def backfill(settings, connect, first: date, last: date, names=None, remote=None) -> dict:
    """回补 [first, last] 的因子表。返回 {"state": "done" | "busy" | "empty", …}。
    remote：拷数据的来源（测试里传 sync.LocalRemote）；默认：在桶上时是那个桶，不在桶上时直接在数据目录上算。"""
    from quantlab.data.portal import DataPortal
    from quantlab.factors.api import build_features, merge_existing, with_month_rows, write_features
    from quantlab.jobs.daily import PIPELINE_LOCK

    if (last - first).days > MAX_DAYS:
        raise ValueError(f"一次最多回补 {MAX_DAYS} 天：{first} 到 {last} 太长，按年分开调")
    t0 = time.monotonic()
    with connect() as conn, advisory_lock(conn, PIPELINE_LOCK) as got:
        if not got:
            return {"state": "busy", "detail": "每日流水线（或另一个写数据的任务）正在跑，过一会儿再试"}
        writer = gcs.install(settings)
        try:
            target = Store(settings.data_root, writer.current() if writer else None)
            work = _work_copy(settings, target, remote)
            portal = DataPortal(work)
            limit = cal.next_session(portal.at(None).visible_through)
            days = [d for d in cal.sessions_between(first, min(last, limit)) if d <= limit] if first <= limit else []
            if not days:
                return {"state": "empty", "detail": f"{first} 到 {last} 之间没有能算的日子（数据到 {limit} 的前一天）"}
            df = build_features(portal, days, grid="D", names=names)
            if names:
                df = merge_existing(DataPortal(target), df)
            df = with_month_rows(DataPortal(target), df)
            version = write_features(target, df, note=f"回补因子表 {days[0]}..{days[-1]}（服务端）")
        finally:
            if writer is not None:
                gcs.uninstall()
    out = {"state": "done", "first": days[0], "last": days[-1], "days": len(days), "rows": len(df),
           "version": version, "seconds": round(time.monotonic() - t0)}
    log("jobs.features.done", **out)
    return out


def _work_copy(settings, target: Store, remote=None) -> Store:
    """算因子用的数据：在桶上时把 core 层的表按 target 的清单拷到容器里；不在桶上（本机、测试）直接用 target。"""
    from quantlab.data import sync
    if remote is None:
        if not settings.data_bucket:
            return target
        remote = sync.GcsRemote(f"gs://{settings.data_bucket.removeprefix('gs://')}")
    core = [t for t in target.manifest["tables"] if TABLES.get(t) is not None and TABLES[t].layer == "core"]
    sync.pull(remote, WORK, target.version, tables=core, log=lambda *_: None)
    return Store(WORK, target.version)
