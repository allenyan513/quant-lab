"""GET /api/caps/reviews, /api/caps/suspects; POST /api/caps/reviews: the data
quality page - the hand-checked market caps (qf/data/caps.py) and what the
checks flag that has no verdict yet, and a verdict written from the page.

A verdict is written with caps.add, the same line a person would add to
qf/data/cap_reviews.csv; you check `git diff` and commit it. Data applies the
verdicts when it loads the monthly table, so after a write the pages start
from a fresh Data (a job already running keeps the one it has)."""

from __future__ import annotations

import threading

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from qf.api.jsonify import rows
from qf.data import caps, spikes
from qf.data.context import Data

router = APIRouter()
_write = threading.Lock()


class ReviewIn(BaseModel):
    sid: str
    first: str                  # YYYY-MM
    last: str | None = None     # None: still so in the newest month
    verdict: str
    reason: str


def reviews_stamp() -> tuple[float, float]:
    """When the hand-made verdicts last changed: both change what Data loads."""
    return caps.REVIEWS.stat().st_mtime, spikes.REVIEWS.stat().st_mtime


def _names(data: Data) -> pd.DataFrame:
    return data.table("securities").set_index("sid")[["ticker", "name"]]


def _reviews(data: Data) -> pd.DataFrame:
    r = caps.reviews()
    r["name"] = _names(data)["name"].reindex(r["sid"]).to_numpy()
    return r


@router.get("/caps/reviews")
def get_reviews(request: Request) -> dict:
    r = _reviews(request.app.state.data)
    return {"reviews": rows(r), "reasons": r["reason"].value_counts().index.tolist(),
            "checks": {"large": caps.LARGE, "shares_x": caps.SHARES_X, "turnover": caps.SHARES_TURNOVER,
                       "jump_x": caps.JUMP_X}}


@router.get("/caps/suspects")
def get_suspects(request: Request, month: str | None = None) -> dict:
    """One month's flags, and how many each month has (to find the rest)."""
    data: Data = request.app.state.data
    m = data.table("monthly")
    rev = caps.reviews()
    months = sorted(m["month"].unique())
    try:
        mo = pd.Period(month, "M") if month else months[-1]
    except ValueError:
        raise HTTPException(422, f"month is YYYY-MM, not {month!r}") from None
    if mo not in set(months):
        raise HTTPException(404, f"no month {mo} in the store")
    counts = {str(x): n for x in months if (n := len(caps.suspects(m, x, rev)))}
    s = caps.suspects(m, mo, rev)
    names = _names(data)
    s["name"] = names["name"].reindex(s["sid"]).to_numpy()
    snap = m[m["month"] == mo].set_index("sid")
    s["sector"] = snap["sector"].reindex(s["sid"]).to_numpy()
    s["ret"] = snap["ret"].reindex(s["sid"]).to_numpy()
    s["prev_mcap"] = m[m["month"] == mo - 1].set_index("sid")["mcap"].reindex(s["sid"]).to_numpy()
    mine = rev[rev["sid"].isin(s["sid"])]
    return {"month": str(mo), "months": [str(x) for x in months], "counts": counts, "suspects": rows(s),
            "verdicts": rows(mine)}


def fresh_data(app) -> None:
    old: Data = app.state.data
    app.state.data = Data(old.store, engine=old.engine, universe=old.universe)
    app.state.engine_data = None
    app.state.sue_studies = None
    getattr(app.state, "status_cache", {}).clear()
    getattr(app.state, "paper_cache", {}).clear()
    app.state.reviews_stamp = reviews_stamp()
    app.state.store_version = app.state.data.store.version()


@router.post("/caps/reviews", status_code=201)
def post_review(b: ReviewIn, request: Request) -> dict:
    app = request.app
    names = _names(app.state.data)
    if b.sid not in names.index:
        raise HTTPException(404, f"no company {b.sid!r} in the store")
    for k in ("first", "last"):
        v = getattr(b, k)
        if v and not (len(v) == 7 and v[4] == "-" and v[:4].isdigit() and v[5:].isdigit()):
            raise HTTPException(422, f"{k} is YYYY-MM, not {v!r}")
    with _write:
        if reviews_stamp() != app.state.reviews_stamp:
            raise HTTPException(409, "cap_reviews.csv 在 qf web 启动以后被改过：重启 python -m qf web 再写")
        try:
            line = caps.add(b.sid, str(names.loc[b.sid, "ticker"]), b.first, b.last or None, b.verdict, b.reason)
        except ValueError as e:
            raise HTTPException(409 if "overlaps" in str(e) else 422, str(e)) from None
        fresh_data(app)
    return {"line": line, "file": "qf/data/cap_reviews.csv"}
