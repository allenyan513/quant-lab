"""GET /api/runs, /api/runs/{id}, /api/runs/{id}/holdings: the backtests saved
in runs/ (Run.save in qf/backtest.py), read back from their files. The
headline numbers are qf.analytics.performance's, the same as report.md; the
exposures, attribution and intervals are the tables analyze() saved."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, HTTPException, Request

from qf.analytics import performance as P
from qf.api.jsonify import columns, record, rows, value
from qf.data.context import Context, Data

router = APIRouter()
ANALYSIS = ["rolling", "confidence", "sectors", "styles", "sectors_active", "styles_active", "attribution"]
_cache: dict[tuple, dict] = {}


def _folder(root: Path, run_id: str) -> Path:
    d = root / run_id
    if "/" in run_id or ".." in run_id or not (d / "run.json").exists():
        raise HTTPException(404, f"no saved run {run_id!r} in runs/")
    return d


def _monthly(d: Path) -> pd.DataFrame:
    m = pd.read_parquet(d / "monthly.parquet")
    m.index = pd.PeriodIndex(m.index, freq="M")
    return m


def headline(d: Path) -> dict:
    """One row of the list: settings and the numbers report.md leads with."""
    key = (str(d), (d / "monthly.parquet").stat().st_mtime)
    if key not in _cache:
        cfg = json.loads((d / "run.json").read_text())
        m = _monthly(d)
        strat = m["strategy"].dropna()
        first = next((b for b in cfg.get("benchmarks", []) if b in m), None)
        vs = P.versus(strat, m[first]) if first else {}
        _cache[key] = record({
            "id": d.name, "strategy": cfg["strategy"]["name"], "created": cfg.get("created"),
            "start": cfg.get("start"), "end": cfg.get("end"), "universe": cfg.get("universe"), "fill": cfg.get("fill"),
            "data_version": cfg.get("data_version"), "code_version": cfg.get("code_version"),
            "months": len(strat), "return_year": P.annual(strat), "sharpe": P.summary(strat)["Sharpe (no rf)"],
            "benchmark": first, "active_month": vs.get("active / month"), "active_t": vs.get("NW t"),
            "analysis": (d / "styles.parquet").exists(),
        })
    return _cache[key]


def listing(root: Path) -> list[dict]:
    """Every saved run, newest first."""
    if not root.exists():
        return []
    found = [headline(d) for d in root.iterdir() if (d / "run.json").exists() and (d / "monthly.parquet").exists()]
    return sorted(found, key=lambda r: r["created"] or "", reverse=True)


@router.get("/runs")
def list_runs(request: Request) -> list[dict]:
    return listing(request.app.state.runs)


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request) -> dict:
    d = _folder(request.app.state.runs, run_id)
    cfg = json.loads((d / "run.json").read_text())
    m = _monthly(d)
    strat = m["strategy"].dropna()
    benches = {b: m[b] for b in m.columns if b != "strategy"}
    daily = pd.read_parquet(d / "daily.parquet")
    nav = daily[[c for c in daily.columns if c.endswith("_nav")]].rename(columns=lambda c: c[:-4])
    nav = nav / nav.iloc[0]
    out = {
        "id": run_id, "config": record({k: v for k, v in cfg.items() if k != "trials"}),
        "trials": cfg.get("trials"), "headline": headline(d),
        "summary": {name: record(P.summary(s.dropna())) for name, s in [("strategy", strat), *benches.items()]},
        "versus": {b: record(P.versus(strat, s)) for b, s in benches.items()},
        "by_year": rows(P.by_year(strat, benches), "year"),
        "monthly": columns(m, "month"),
        "nav": columns(nav, "date"),
        "drawdown": columns((nav / nav.cummax() - 1), "date"),
        "costs": {"total": value(daily["strategy_cost"].sum()),
                  "turnover_year": value(daily["strategy_turnover"].sum() / max(len(strat), 1) * 12)},
        "decisions": sorted({value(x) for x in pd.read_parquet(d / "targets.parquet", columns=["date"])["date"]}),
    }
    for name in ANALYSIS:
        f = d / f"{name}.parquet"
        if f.exists():
            t = pd.read_parquet(f)
            out[name] = rows(t, "row") if name in ("confidence", "attribution") else columns(t, "date")
    return out


@router.get("/runs/{run_id}/holdings")
def get_holdings(run_id: str, request: Request, date: str | None = None) -> dict:
    """One decision: the target weights with each company's name, sector,
    market cap and SUE then, and what was bought, sold and resized."""
    d = _folder(request.app.state.runs, run_id)
    t = pd.read_parquet(d / "targets.parquet")
    dates = sorted(t["date"].unique())
    day = pd.Timestamp(date) if date else pd.Timestamp(dates[-1])
    if day not in set(pd.to_datetime(dates)):
        raise HTTPException(404, f"{run_id} made no decision on {day:%Y-%m-%d}")
    data: Data = request.app.state.data
    w = t[t["date"] == day].set_index("sid")["weight"]
    w = w[w != 0]
    # Trades are dated when they fill (next_close: the next session), so take
    # the first fill day from this decision up to the next one.
    tr = pd.read_parquet(d / "trades.parquet")
    tr["date"] = pd.to_datetime(tr["date"])
    later = [pd.Timestamp(x) for x in dates if pd.Timestamp(x) > day]
    window = tr[(tr["date"] >= day) & (tr["date"] < later[0] if later else True)]
    tr = window[window["date"] == window["date"].min()].set_index("sid") if len(window) else window.set_index("sid")
    sids = w.index.union(tr.index)
    ctx = Context(data, day)
    snap = ctx.monthly(["mcap", "sector"], sids)
    sue = ctx.latest("earnings", sids, ["sue"], max_age_days=120)["sue"]
    sec = data.table("securities").set_index("sid")
    info = pd.DataFrame(index=sids)
    info["ticker"] = sec["ticker"].reindex(sids)
    info["name"] = sec["name"].reindex(sids)
    info["sector"] = snap["sector"].reindex(sids)
    info["mcap"] = snap["mcap"].reindex(sids)
    info["sue"] = sue.reindex(sids)
    info["weight"] = w.reindex(sids).fillna(0.0)
    info["before"] = tr["before"].reindex(sids) if len(tr) else None
    info["after"] = tr["after"].reindex(sids) if len(tr) else None
    held = info[info["weight"] != 0].sort_values(["weight", "mcap"], ascending=False)
    moved = info[info["before"].notna()].copy()
    moved["action"] = ["buy" if b == 0 else "sell" if a == 0 else "resize"
                       for b, a in zip(moved["before"], moved["after"])]
    return {"date": f"{day:%Y-%m-%d}", "dates": [value(x) for x in dates],
            "holdings": rows(held.drop(columns=["before", "after"]), "sid"),
            "trades": rows(moved.sort_values(["action", "ticker"]), "sid")}
