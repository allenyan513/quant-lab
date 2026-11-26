"""Analyst rating changes (ratings table): each upgrade, downgrade, initiation and reiteration, with date and firm.

Sources:
- grades: per security, full history (AAPL has 1,800+ entries since 2012). For loading and backfill. Fields date,
  gradingCompany,
  previousGrade, newGrade, action.
- grades-latest-news: the latest rating news of the whole market, paged in reverse time order. For the daily update:
  stop once a page is older than last time.
  Fields publishedDate (UTC time), gradingCompany, previousGrade, newGrade, action.

Known date: a rating is public at that day's close, so it is that day (if not a trading day, rolled to the next trading
day). latest-news has the publication time,
and anything published after 16:00 Eastern counts as the next trading day. If one firm has several entries for the same
security on the same day, keep the last one.
"""
from datetime import date, datetime, time

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.core import NY
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient

COLUMNS = list(TABLES["ratings"].columns)
NEWS_PAGE = 100
MAX_PAGES = 30


def fetch_history(fmp: FmpClient, symbols: dict[str, int]) -> tuple[pd.DataFrame, list[str]]:
    """The full rating history of each security. Returns (rows of ratings, codes that could not be fetched). One call
    per security."""
    frames, failed = [], []
    for p, got in fmp.get_many("grades", [{"symbol": s} for s in symbols]):
        if got is None:
            failed.append(p["symbol"])
        elif got:
            frames.append(rating_rows(symbols[p["symbol"]], got))
    return _concat(frames), sorted(failed)


def fetch_latest(fmp: FmpClient, symbols: dict[str, int], since: date) -> pd.DataFrame:
    """Rating news of the whole market since since (inclusive), keeping only tracked securities. 100 per page; stop once
    a page is older than since."""
    by_symbol: dict[str, list[dict]] = {}
    for page in range(MAX_PAGES):
        got = fmp.get("grades-latest-news", page=str(page), limit=str(NEWS_PAGE))
        if not got:
            break
        oldest = None
        for x in got:
            day = _news_day(x.get("publishedDate"))
            if day is None:
                continue
            oldest = day if oldest is None else min(oldest, day)
            if day >= since and x.get("symbol") in symbols:
                by_symbol.setdefault(x["symbol"], []).append({**x, "date": day.isoformat()})
        if oldest is not None and oldest < since:
            break
    return _concat([rating_rows(symbols[s], rows) for s, rows in by_symbol.items()])


def rating_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """One security's rating records -> rows of the ratings table. Pure function.
    date prefers publishedDate (converted to Eastern; if published after 16:00 the known date rolls forward), otherwise
    date. Rows with no firm name are dropped."""
    out = []
    for x in rows:
        firm = (x.get("gradingCompany") or "").strip()
        if not firm:
            continue
        published = _published(x.get("publishedDate"))
        if published is not None:
            day = published.date()
            known = cal.next_session(day) if published.time() >= time(16, 0) or not cal.is_session(day) else day
        else:
            try:
                day = date.fromisoformat(str(x.get("date"))[:10])
            except ValueError:
                continue
            known = day if cal.is_session(day) else cal.next_session(day)
        out.append({"sid": sid, "date": day, "firm": firm, "action": x.get("action") or "",
                    "from_grade": x.get("previousGrade") or None, "to_grade": x.get("newGrade") or None,
                    "known_date": known})
    if not out:
        return pd.DataFrame(columns=COLUMNS)
    d = pd.DataFrame(out, columns=COLUMNS)
    d["date"], d["known_date"] = pd.to_datetime(d["date"]), pd.to_datetime(d["known_date"])
    return d.drop_duplicates(["sid", "date", "firm"], keep="first").sort_values("date").reset_index(drop=True)


def _published(text) -> datetime | None:
    if not text:
        return None
    try:
        return pd.Timestamp(text).tz_convert(NY).to_pydatetime() if pd.Timestamp(text).tzinfo else \
            pd.Timestamp(text).tz_localize("UTC").tz_convert(NY).to_pydatetime()
    except (ValueError, TypeError):
        return None


def _news_day(text) -> date | None:
    t = _published(text)
    return t.date() if t is not None else None


def _concat(frames: list[pd.DataFrame]) -> pd.DataFrame:
    frames = [f for f in frames if len(f)]
    if not frames:
        return pd.DataFrame(columns=COLUMNS)
    return pd.concat(frames, ignore_index=True).drop_duplicates(["sid", "date", "firm"], keep="first")
