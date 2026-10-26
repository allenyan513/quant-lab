"""GET /api/status - the overview page: what the store holds and how fresh it is.

    store      root, version, each dataset's rows and when it was written
    sessions   the first and last trading day in the calendar
    universe   per month: companies, eligible, eligible at $10B+ (columns)
    latest     the newest month's counts and the market caps to look at
               (qf.data.caps.suspects - the same list `qf data check-caps` prints)
    reviews    how many hand-checked verdicts, wrong / real
    backups    local snapshots in data/qf_backup/ (R2 is not asked: no network)
    runs       backtests saved in runs/
"""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, Request

from qf import paths
from qf.data import backup, caps
from qf.data.context import Data

router = APIRouter()
LARGE = 10e9


def _month(p) -> str:
    return str(pd.Period(p, "M"))


def build(data: Data) -> dict:
    store = data.store
    manifest = store.manifest()
    m = data.table("monthly")
    ok = m["eligible"].fillna(False).astype(bool)
    by = (m.assign(eligible=ok, large=ok & (m["mcap"] >= LARGE))
           .groupby("month").agg(companies=("sid", "size"), eligible=("eligible", "sum"), large=("large", "sum")))
    latest = by.index.max()
    sus = caps.suspects(m, latest)
    rev = caps.reviews()
    sessions = data.calendar.sessions()
    snaps = [p.name for p in sorted((p for p in backup.SNAPSHOTS.glob("[!.]*") if p.is_dir()),
                                    key=lambda p: p.stat().st_mtime, reverse=True)] \
        if backup.SNAPSHOTS.exists() else []
    runs = paths.ROOT / "runs"
    return {
        "store": {"root": str(store.root), "version": store.version(),
                  "datasets": [{"name": n, "rows": manifest.get(n, {}).get("rows"),
                                "written": manifest.get(n, {}).get("written"),
                                "note": manifest.get(n, {}).get("note", "")} for n in store.names()]},
        "sessions": {"first": f"{sessions[0]:%Y-%m-%d}", "last": f"{sessions[-1]:%Y-%m-%d}", "count": len(sessions)},
        "universe": {"month": [_month(p) for p in by.index], "companies": by["companies"].astype(int).tolist(),
                     "eligible": by["eligible"].astype(int).tolist(), "large": by["large"].astype(int).tolist()},
        "latest": {"month": _month(latest), "companies": int(by.loc[latest, "companies"]),
                   "eligible": int(by.loc[latest, "eligible"]), "large": int(by.loc[latest, "large"]),
                   "suspects": [{"sid": r.sid, "ticker": r.ticker, "mcap": float(r.mcap), "why": r.why,
                                 "shares_x": None if pd.isna(r.shares_x) else round(float(r.shares_x), 2),
                                 "jump_x": None if pd.isna(r.jump_x) else round(float(r.jump_x), 2)}
                                for r in sus.itertuples()]},
        "reviews": {"wrong": int((rev["verdict"] == "wrong").sum()), "real": int((rev["verdict"] == "real").sum())},
        "backups": snaps,
        "runs": sum(1 for p in runs.iterdir() if p.is_dir()) if runs.exists() else 0,
    }


@router.get("/status")
def get_status(request: Request) -> dict:
    """Computed once per store version: the monthly table does not change
    while `qf web` runs, unless the store is rebuilt underneath it."""
    data: Data = request.app.state.data
    key = data.store.version()
    cache = request.app.state.__dict__.setdefault("status_cache", {})
    if key not in cache:
        cache.clear()
        cache[key] = build(data)
    return cache[key]
