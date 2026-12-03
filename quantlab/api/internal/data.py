"""Data: dataset catalog, checks, versions, review of suspicious values, the data-issue queue, raw data of a single security.

    GET  /api/data/tables
    GET  /api/data/versions?limit=
    GET  /api/data/checks?day=
    GET  /api/data/blocked      whether the data update is stuck, where, and how to release it ({"blocked": null} = not stuck);
                                when stuck it carries release: the next scheduled run, grading days without results, which days need a manual rerun (jobs.schedule.release_plan)
    GET  /api/data/suspects?kind=cap|price|split        suspicious values not yet judged; split means splits the latest check flagged (stock quarantined) and not yet judged.
                                cap and price only look at the last q.REVIEW_DAYS days (since). First read what the pipeline precomputed into data_flags;
                                if missing (or not for this data) compute on the spot and store it back; one kind is computed once at a time, and the result stays in memory
    GET  /api/data/window?kind=&sid=&day=&last_day=     prices and market caps for 30 trading days around a suspicious value (the small chart on the review page)
    POST /api/data/reviews      {kind, sid, day, last_day?, verdict, note}: with last_day the whole stretch is judged together; for split, day is the split day
    GET  /api/data/reviews?kind=
    GET  /api/data/issues?status=open   each row carries symbol (the current ticker of the sid)
    POST /api/data/issues/{id}  {status, note}
    GET  /api/data/securities/{symbol}
    GET  /api/data/quarantine   stocks left out of every read by a per-stock check, with the verdict given each

Tables for check results, verdicts and the issue queue are in sql/030; verdicts are written with set_verdict of data.quality. The data directory is read with
DataPortal(store) (everything visible); Store is only used for manifest info (info, versions).

pandas, the data checks (quality) and DataPortal are imported inside the endpoints that need them (review, window, security, blocked), not at module
level: the console API is built at startup, and the tables / versions / checks / issues pages read only Neon and the manifest (issue #268).
"""
from __future__ import annotations

import bisect
import threading
from datetime import date
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from quantlab.contracts.schemas import TABLES
from quantlab.data.store import Store
from quantlab.live import outputs

from ..identity import require_admin
from .common import need_store, plain, records, save_if_allowed
from .overview import latest_checks

if TYPE_CHECKING:
    import pandas as pd

    from quantlab.data.portal import DataPortal

SET_BY = "console"           # changes by local and the master token; changes by a signed-in person record their email (by())


def by(request: Request) -> str:
    """Who changed it: a signed-in person records their email, others (local, master token) record console."""
    c = getattr(request.state, "caller", None)
    return (c.email or c.user_id) if c is not None and c.kind == "member" else SET_BY
WINDOW = 30
HISTORY_VERSIONS = 60           # when computing "last change of each table", look back at most this many versions
# The review page's suspicious market caps and prices only scan the last this-many days. Scanning the whole history of peaks needs 5 GB of memory; on 2026-11-25 several requests together blew up the 8 GiB online instance
# (about 0.7 GB per year, about 1.4 GB for two years). For older ones look locally on the command line: ql admin data suspects --kind cap --from <date>


ReviewKind = Literal["cap", "price", "split"]


class Review(BaseModel):
    kind: ReviewKind
    sid: int
    day: date
    last_day: date | None = None
    verdict: Literal["real", "wrong"]
    note: str = ""


class Issue(BaseModel):
    status: Literal["open", "resolved", "ignored"]
    note: str = ""


def last_changes(store: Store) -> dict[str, str]:
    """Which version committed the last change of each table (time). Looks back at most HISTORY_VERSIONS versions; older ones get the time of the oldest."""
    versions = [v for v in Store.versions(store.root) if v["created_at"] <= _created(store)][:HISTORY_VERSIONS]
    parts = [Store(store.root, v["version"]).manifest["tables"] for v in versions]
    out = {}
    for t in store.tables():
        when = versions[-1]["created_at"] if versions else None
        for i in range(len(versions) - 1):
            if parts[i].get(t, {}).get("partitions") != parts[i + 1].get(t, {}).get("partitions"):
                when = versions[i]["created_at"]
                break
        out[t] = when
    return out


def _created(store):
    return store.manifest.get("created_at", "9999")


def build(connect, settings, p):
    router = APIRouter(prefix="/data")
    cache: dict = {}
    flagged: dict = {}                                       # (data fingerprint, kind, start) -> result of q.flags; only the newest of each kind is kept
    locks = {"cap": threading.Lock(), "price": threading.Lock()}

    def flags_of(store, kind, since):
        """Use memory if there; otherwise first read what the pipeline precomputed in the database (data_flags); only if neither, compute now (a new instance must first download about 530 MB) and store it back.
        One kind is computed once at a time: later requests wait and take the result computed by the first."""
        from quantlab.data import quality as q
        key = (q.flags_key(store), kind, since)
        with locks[kind]:
            if key not in flagged:
                for k in [k for k in flagged if k[1] == kind]:
                    del flagged[k]
                with connect() as conn:
                    got = q.load_flags(conn, store, kind, since)
                if got is None:
                    got = q.flags(store, kind, first=since)
                    save_if_allowed(connect, lambda conn: q.save_flags(conn, store, kind, since, got))
                flagged[key] = got
            return flagged[key]

    def portal(store):
        key = ("portal", store.version)
        if key not in cache:
            from quantlab.data.portal import DataPortal
            cache.clear()
            cache[key] = DataPortal(store, quarantined=True)      # a human inspects the data: quarantined stocks too
        return cache[key]

    @router.get("/tables")
    def tables():
        store = need_store(p)
        key = ("changes", store.version)
        if key not in cache:
            cache[key] = last_changes(store)
        changed = cache[key]
        out = [{"name": t, "layer": TABLES[t].layer if t in TABLES else "?", **store.info(t), "changed_at": changed.get(t)}
               for t in store.tables()]
        return {"version": store.version, "created_at": store.manifest.get("created_at"), "tables": out}

    @router.get("/versions")
    def versions(limit: Annotated[int, Query(ge=1, le=1000)] = 50):
        store = need_store(p)
        return {"versions": Store.versions(store.root)[:limit]}

    @router.get("/checks")
    def checks(day: date | None = None):
        with connect() as conn:
            days = [r["day"] for r in conn.execute(
                "select distinct day from data_checks order by day desc limit 60").fetchall()]
            if day is None:
                day, rows = latest_checks(conn)
            else:
                rows = conn.execute("select distinct on (name) name, level, ok, detail, checked_at, data_version "
                                    "from data_checks where day = %s order by name, checked_at desc", (day,)).fetchall()
        rows = sorted(rows, key=lambda r: (r["ok"], r["level"] != "block", r["name"]))
        return {"day": day, "days": days, "checks": rows}

    @router.get("/blocked")
    def blocked():
        from quantlab.data.blocked import blocked as stuck
        from quantlab.jobs import schedule
        with connect() as conn:
            b = stuck(conn)
            if b is not None:
                b["release"] = schedule.release_plan(p.runs_root.parent, p.now(), outputs.output_strategies(p.strategies_root))
        return {"blocked": b}

    @router.get("/suspects")
    def suspects(kind: ReviewKind = "cap"):
        from quantlab.data import quality as q
        if kind == "split":
            with connect() as conn:
                s = q.pending_splits(conn, q.DbReviews(connect))
            return {"kind": kind, "since": None, "suspects": records(s)}
        store = need_store(p)
        since = q.review_since(store)
        s = q.suspects(store, kind, q.DbReviews(connect), first=since, flagged=flags_of(store, kind, since))
        return {"kind": kind, "since": since, "suspects": records(s)}

    @router.get("/quarantine")
    def quarantined():
        """Stocks left out of every read because a per-stock check failed (quantlab/data/quarantine.py), with the
        verdict a human gave each. A small table in the data plus data_reviews."""
        from quantlab.data import quality as q
        from quantlab.data import quarantine
        store = need_store(p)
        return {"version": store.version, "quarantined": plain(quarantine.listing(store, q.DbReviews(connect)))}

    @router.get("/window")
    def window(kind: ReviewKind, sid: int, day: date, last_day: date | None = None):
        store = need_store(p)
        pt = portal(store)
        sessions = pt.sessions()
        first = _offset(sessions, day, -WINDOW)
        last = _offset(sessions, last_day or day, WINDOW)
        px = pt.prices([sid], ("close",), first, last, adjust="raw").reset_index()
        cap = store_cap(pt, sid, first, last)
        merged = px[["date", "close"]].merge(cap, on="date", how="outer").sort_values("date")
        return {"sid": sid, "symbol": plain(pt.symbols([sid]).iloc[0]), "first": first, "last": last,
                "series": records(merged)}

    @router.post("/reviews", dependencies=[Depends(require_admin)])
    def review(body: Review, request: Request):
        from quantlab.data import quality as q
        who = by(request)
        with connect() as conn:
            if body.last_day and body.last_day != body.day:
                if body.last_day < body.day:
                    raise HTTPException(400, "The last day is before the first day")
                n = q.set_verdict_range(conn, body.kind, body.sid, body.day, body.last_day, body.verdict, who,
                                        body.note)
            else:
                q.set_verdict(conn, body.kind, body.sid, body.day, body.verdict, who, body.note)
                n = 1
        return {"ok": True, "days": n}

    @router.get("/reviews")
    def reviews(kind: ReviewKind | None = None, limit: Annotated[int, Query(ge=1, le=20000)] = 2000):
        where, args = ("where kind = %s", [kind]) if kind else ("", [])
        with connect() as conn:
            rows = conn.execute(f"select kind, sid, day, verdict, set_by, note, set_at from data_reviews {where} "
                                "order by set_at desc, sid, day limit %s", (*args, limit)).fetchall()
        _add_symbols(rows)
        return {"reviews": rows}

    def _add_symbols(rows):
        """Add symbol to each row (the current ticker of the sid; None if there is no sid or the data directory is not built yet)."""
        store = p.open_store()
        sids = [r["sid"] for r in rows if r["sid"] is not None]
        names = {}
        if store is not None and sids:
            found = portal(store).symbols(sids)
            names = found[~found.index.duplicated()]
        for r in rows:
            r["symbol"] = plain(names.get(r["sid"])) if r["sid"] is not None else None

    @router.get("/issues")
    def issues(status: Literal["open", "resolved", "ignored", "all"] = "open",
               limit: Annotated[int, Query(ge=1, le=2000)] = 500):
        where, args = ("", []) if status == "all" else ("where status = %s", [status])
        with connect() as conn:
            rows = conn.execute(f"select id, kind, sid, detail, status, created_at, resolved_at, resolved_by "
                                f"from data_issues {where} order by created_at desc, id desc limit %s",
                                (*args, limit)).fetchall()
        _add_symbols(rows)
        return {"issues": rows}

    @router.post("/issues/{issue_id}", dependencies=[Depends(require_admin)])
    def set_issue(issue_id: int, body: Issue, request: Request):
        with connect() as conn:
            row = conn.execute("select detail from data_issues where id = %s", (issue_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "No such issue")
            detail = dict(row["detail"] or {})
            if body.note:
                detail["note"] = body.note
            done = body.status != "open"
            conn.execute("update data_issues set status = %s, detail = %s, resolved_at = case when %s then now() end, "
                         "resolved_by = case when %s then %s end where id = %s",
                         (body.status, Jsonb(detail), done, done, by(request), issue_id))
        return {"ok": True}

    @router.get("/securities/{symbol}")
    def security(symbol: str):
        store = need_store(p)
        pt = portal(store)
        symbol = symbol.strip().upper()
        sid = _find_sid(pt, symbol)
        if sid is None:
            raise HTTPException(404, f"Symbol {symbol} not found (current or past)")
        sec = pt.securities().loc[sid]
        last = pt.visible_through
        sessions = pt.sessions(None, last)
        first = sessions[-250] if len(sessions) >= 250 else (sessions[0] if sessions else last)
        raw = pt.prices([sid], ("open", "high", "low", "close", "volume"), first, last, adjust="raw").reset_index()
        adj = pt.prices([sid], ("close",), first, last, adjust="total").reset_index().rename(columns={"close": "adj_close"})
        prices = raw.merge(adj[["date", "adj_close"]], on="date", how="left")
        stmts = pt.table("statements", None, "sid = ?", [sid], order="period_end desc, freq, version")
        quarters = stmts[stmts["freq"] == "Q"]
        keep = sorted(quarters["period_end"].unique(), reverse=True)[:12]
        stmts = stmts[(stmts["freq"] == "Q") & stmts["period_end"].isin(keep)]
        latest = stmts.groupby("period_end")["version"].transform("max")
        return {
            "sid": int(sid), "symbol": symbol, "security": plain(sec.to_dict()),
            "symbols": records(pt.table("symbols", None, "sid = ?", [sid], order="start_date")),
            "prices": records(prices),
            "splits": records(pt.table("splits", None, "sid = ?", [sid], order="date")),
            "dividends": records(pt.table("dividends", None, "sid = ?", [sid], order="ex_date")),
            "market_cap": records(store_cap(pt, sid, first, last)),
            "statements": records(stmts.assign(latest=stmts["version"] == latest, restated=stmts.groupby(
                "period_end")["version"].transform("count") > 1)),
        }

    return router


def store_cap(pt: DataPortal, sid: int, first: date, last: date) -> pd.DataFrame:
    """Daily market cap of one security over a stretch (DataPortal.market_cap is for "one day"; here a stretch is needed)."""
    cap = pt.table("market_cap", ["date", "market_cap", "shares"], "sid = ? and date >= ? and date <= ?",
                   [sid, first, last], order="date")
    return cap


def _offset(sessions: list[date], day: date, n: int) -> date:
    if not sessions:
        return day
    i = bisect.bisect_left(sessions, day)
    return sessions[max(0, min(len(sessions) - 1, i + n))]


def _find_sid(pt: DataPortal, symbol: str) -> int | None:
    now = pt.sids([symbol])
    if len(now):
        return int(now.iloc[0])
    old = pt.table("symbols", ["sid", "start_date"], "symbol_pub = ? or symbol_fmp = ?", [symbol, symbol],
                   order="start_date desc")
    return int(old["sid"].iloc[0]) if len(old) else None

