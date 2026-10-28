"""GET /api/universe, /api/companies, /api/companies/{sid}: who was in the
store at a month end, and everything about one company."""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, HTTPException, Request

from qf.api import runs as R
from qf.api.jsonify import columns, rows, value
from qf.data import caps
from qf.data.context import Context, Data
from qf.data.sizes import tiers

router = APIRouter()
STATEMENT_FIELDS = ["revenue", "grossProfit", "operatingIncome", "netIncome", "operatingCashFlow", "freeCashFlow",
                    "totalAssets", "totalDebt", "totalStockholdersEquity", "weightedAverageShsOut"]


def _verdicts(sids: pd.Index, month: pd.Period) -> pd.Series:
    """The hand-checked verdict in force for each company at `month`."""
    probe = pd.DataFrame({"sid": sids, "month": month})
    v = pd.Series(None, index=sids, dtype=object)
    v[caps.judged(probe, "real")] = "real"
    v[caps.judged(probe, "wrong")] = "wrong"
    return v


@router.get("/universe")
def get_universe(request: Request, month: str | None = None, min_mcap: float = 0.0,
                 eligible_only: bool = True) -> dict:
    """The companies at one month end (default: the newest), largest first,
    with each one's SUE then (an announcement at most 120 days old, as P10)."""
    data: Data = request.app.state.data
    m = data.table("monthly")
    months = sorted(m["month"].unique())
    mo = pd.Period(month, "M") if month else months[-1]
    if mo not in set(months):
        raise HTTPException(404, f"no month {mo} in the store")
    now = m[m["month"] == mo]
    if eligible_only:
        now = now[now["eligible"].fillna(False).astype(bool)]
    now = now[now["mcap"].fillna(0) >= min_mcap].set_index("sid")
    ctx = Context(data, now["month_end"].iloc[0]) if len(now) else None
    sue = ctx.latest("earnings", now.index, ["sue"], max_age_days=120)["sue"] if ctx else pd.Series(dtype=float)
    names = data.table("securities").set_index("sid")["name"]
    out = pd.DataFrame({"ticker": now["ticker"], "name": names.reindex(now.index), "sector": now["sector"],
                        "mcap": now["mcap"], "price": now["price"], "ret": now["ret"], "eligible": now["eligible"],
                        "sue": sue.reindex(now.index), "verdict": _verdicts(now.index, mo)})
    return {"month": str(mo), "months": [str(x) for x in months], "count": len(out),
            "companies": rows(out.sort_values("mcap", ascending=False), "sid")}


@router.get("/companies")
def search(request: Request, q: str = "", limit: int = 20) -> list[dict]:
    """By ticker (exact first, then prefix) or name (contains), largest first."""
    data: Data = request.app.state.data
    q = q.strip().upper()
    if not q:
        return []
    sec = data.table("securities")
    m = data.table("monthly")
    last = m.sort_values("month").drop_duplicates("sid", keep="last").set_index("sid")
    hit = sec[sec["ticker"].str.upper().str.startswith(q) | sec["name"].fillna("").str.upper().str.contains(q, regex=False)]
    hit = hit.assign(exact=hit["ticker"].str.upper() == q, mcap=last["mcap"].reindex(hit["sid"]).to_numpy(),
                     month=last["month"].reindex(hit["sid"]).astype(str).to_numpy())
    hit = hit.sort_values(["exact", "mcap"], ascending=[False, False]).head(limit)
    return rows(hit[["sid", "ticker", "name", "sector", "mcap", "month", "last_month"]])


@router.get("/companies/{sid}")
def get_company(sid: str, request: Request) -> dict:
    data: Data = request.app.state.data
    sec = data.table("securities").set_index("sid")
    if sid not in sec.index:
        raise HTTPException(404, f"no company {sid!r}")
    m = data.table("monthly")
    mine = m[m["sid"] == sid].sort_values("month").set_index("month")
    # Its size tier each month: market-cap rank among that month's eligible
    # companies, as the factor studies rank them (qf/data/sizes.py).
    ok = m[m["eligible"].fillna(False).astype(bool) & m["month"].isin(mine.index)]
    t = tiers(ok["mcap"], ok["month"])[(ok["sid"] == sid).to_numpy()].set_index(ok.loc[ok["sid"] == sid, "month"])
    mine = mine.assign(cap_rank=t["rank"].reindex(mine.index), tier=t["tier"].reindex(mine.index))
    px = data.matrix("adj_close")
    daily = px[sid].dropna() if sid in px.columns else pd.Series(dtype=float)
    e = data.table("earnings")
    e = e[e["sid"] == sid].sort_values("announced")
    st = data.table("statements")
    st = st[(st["sid"] == sid) & (st["kind"] == "quarter")].sort_values("period_end").drop_duplicates("period_end", keep="last")
    rev = caps.reviews()
    held = []
    for r in R.listing(request.app.state.runs):
        t = pd.read_parquet(request.app.state.runs / r["id"] / "targets.parquet")
        t = t[(t["sid"] == sid) & (t["weight"] != 0)]
        if len(t):
            held.append({"run": r["id"], "strategy": r["strategy"],
                         "dates": [value(x) for x in sorted(t["date"].unique())],
                         "weight": [value(x) for x in t.sort_values("date")["weight"]]})
    s = sec.loc[sid]
    return {
        "sid": sid, "ticker": s["ticker"], "name": s.get("name"), "sector": s.get("sector"),
        "industry": s.get("industry"), "exchange": s.get("exchange"),
        "first_month": value(s.get("first_month")), "last_month": value(s.get("last_month")),
        "monthly": columns(mine[["ticker", "mcap", "price", "ret", "eligible", "size_group", "cap_rank", "tier"]].astype(
            {"size_group": object}), "month"),
        "daily": {"date": [value(x) for x in daily.index], "close": [value(x) for x in daily.to_numpy()]},
        "earnings": rows(e[["announced", "period_end", "eps_actual", "eps_estimated", "revenue_actual",
                            "revenue_estimated", "sue", "ear"]]),
        "quarters": rows(st[["period_end", "known", *STATEMENT_FIELDS]].tail(12)),
        "reviews": rows(rev[rev["sid"] == sid].drop(columns="sid")),
        "held": held,
    }
