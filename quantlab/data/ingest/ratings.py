"""分析师评级变动（ratings 表）：每一条升级、降级、首次覆盖、维持，带日期和机构。

来源：
- grades：逐只证券，全部历史（AAPL 从 2012 年起 1,800 多条）。装载和回填用。字段 date、gradingCompany、
  previousGrade、newGrade、action。
- grades-latest-news：全市场最新的评级新闻，按时间倒序翻页。每日更新用：翻到比上次更早的就停。
  字段 publishedDate（UTC 时刻）、gradingCompany、previousGrade、newGrade、action。

可知日期：评级当天收盘就公开了，所以是当天（不是交易日就顺延到下一个交易日）。latest-news 有发布时刻，
美东 16:00 以后发的算下一个交易日。同一家机构同一天对同一只证券有几条的，留最后一条。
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
    """每只证券的全部评级历史。返回 (ratings 的行, 取不到的代码)。每只证券一次调用。"""
    frames, failed = [], []
    for p, got in fmp.get_many("grades", [{"symbol": s} for s in symbols]):
        if got is None:
            failed.append(p["symbol"])
        elif got:
            frames.append(rating_rows(symbols[p["symbol"]], got))
    return _concat(frames), sorted(failed)


def fetch_latest(fmp: FmpClient, symbols: dict[str, int], since: date) -> pd.DataFrame:
    """全市场 since（含）以来的评级新闻，只留在跟踪的证券。一页 100 条，翻到比 since 早的就停。"""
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
    """一只证券的评级记录 -> ratings 表的行。纯函数。
    date 优先用 publishedDate（换成美东，16:00 以后发的可知日顺延），没有就用 date。没有机构名的不要。"""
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
