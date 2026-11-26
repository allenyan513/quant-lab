"""数据：数据集目录、检查、版本、可疑值的复核、数据问题的队列、单只证券的原始数据。

    GET  /api/data/tables
    GET  /api/data/versions?limit=
    GET  /api/data/checks?day=
    GET  /api/data/blocked      数据更新卡没卡住、卡在哪、怎么放行（{"blocked": null} = 没卡住）；
                                卡住时带 release：下一次定时、没发布的评级日、哪几天要手动补跑（jobs.schedule.release_plan）
    GET  /api/data/suspects?kind=cap|price|split        没判过的可疑值；split 是最近一次检查卡住、没判过的拆股。
                                cap、price 只看最近 q.REVIEW_DAYS 天（since）。先读流水线算好存在 data_flags 里的，
                                没有（或者不是这份数据的）才现算、存回去；同一种同一时刻只算一次，算好的留在内存里
    GET  /api/data/window?kind=&sid=&day=&last_day=     可疑值前后 30 个交易日的价格和市值（复核页的小图）
    POST /api/data/reviews      {kind, sid, day, last_day?, verdict, note}：给了 last_day 就整段一起判；split 的 day 是拆股日
    GET  /api/data/reviews?kind=
    GET  /api/data/issues?status=open   每行带 symbol（sid 现在的代码）
    POST /api/data/issues/{id}  {status, note}
    GET  /api/data/securities/{symbol}

检查结果、判决、问题队列的表在 sql/030；写判决用 data.quality 的 set_verdict。数据目录用
DataPortal(store) 读（全部可见），Store 只用到清单信息（info、versions）。
"""
import bisect
import threading
from datetime import date
from typing import Annotated, Literal

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from quantlab.contracts.schemas import TABLES
from quantlab.data import quality as q
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.jobs import schedule

from ..identity import require_admin
from .common import need_store, plain, records, save_if_allowed
from .overview import latest_checks

SET_BY = "console"           # 本机和主令牌改的；登录的人改的记他的邮箱（by()）


def by(request: Request) -> str:
    """谁改的：登录的人记邮箱，别的（本机、主令牌）记 console。"""
    c = getattr(request.state, "caller", None)
    return (c.email or c.user_id) if c is not None and c.kind == "member" else SET_BY
WINDOW = 30
HISTORY_VERSIONS = 60           # 算"每张表最后一次改动"时最多往回看几个版本
# 复核页的可疑市值、价格只扫最近这么多天。扫全部历史峰值要 5 GB 内存，2026-11-25 几个请求一起把 8 GiB 的线上实例撑爆了
# （一年约 0.7 GB，两年约 1.4 GB）。更早的用命令行在本机看：ql data suspects --kind cap --from <日期>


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
    """每张表最后一次改动是哪个版本提交的（时间）。最多往回看 HISTORY_VERSIONS 个版本，更早的给最老那个的时间。"""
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
    flagged: dict = {}                                       # (数据指纹, 种类, 起点) -> q.flags 的结果；每种只留最新的
    locks = {"cap": threading.Lock(), "price": threading.Lock()}

    def flags_of(store, kind, since):
        """内存里有就用；没有先读库里流水线算好的（data_flags）；都没有才现算（新实例要先下载约 530 MB），存回库里。
        同一种同一时刻只算一次：后来的请求等着，拿前一个算好的。"""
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
            cache.clear()
            cache[key] = DataPortal(store)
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
        with connect() as conn:
            b = q.blocked(conn)
            if b is not None:
                b["release"] = schedule.release_plan(conn, p.now())
        return {"blocked": b}

    @router.get("/suspects")
    def suspects(kind: ReviewKind = "cap"):
        if kind == "split":
            with connect() as conn:
                s = q.pending_splits(conn, q.DbReviews(connect))
            return {"kind": kind, "since": None, "suspects": records(s)}
        store = need_store(p)
        since = q.review_since(store)
        s = q.suspects(store, kind, q.DbReviews(connect), first=since, flagged=flags_of(store, kind, since))
        return {"kind": kind, "since": since, "suspects": records(s)}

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
        """每行加上 symbol（sid 现在的代码；没有 sid 或数据目录还没建是 None）。"""
        store = p.open_store()
        sids = [r["sid"] for r in rows if r["sid"] is not None]
        names = pd.Series(dtype=object)
        if store is not None and sids:
            names = portal(store).symbols(sids)
            names = names[~names.index.duplicated()]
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
    """一只证券一段日子的每日市值（DataPortal.market_cap 是"某一天"的，这里要一段）。"""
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

