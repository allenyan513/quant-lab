"""财报公告：EPS 和营收的实际值与公告时的预期值（earnings 表）。

来源：
- earnings：逐只证券，全部历史（装载和回填用）。每行 date（公告日）、epsActual、epsEstimated、revenueActual、
  revenueEstimated。还没公告的（将来的日子）实际值是空的，不要。
- earnings-calendar：一段日子里全市场的公告（每日更新用，一次调用）。字段同上。

FMP 没有"盘前还是盘后"（M0-findings 第 5 条），所以 when 留空，报告期末也没有，period_end 留空。
可知日期统一按"公告日后第 2 个交易日"（契约 K2）：不管盘前盘后，到那天收盘一定已经公开了。
"""
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient

COLUMNS = list(TABLES["earnings"].columns)


def fetch_history(fmp: FmpClient, symbols: dict[str, int], limit: int = 120) -> tuple[pd.DataFrame, list[str]]:
    """每只证券最近 limit 次公告。返回 (earnings 的行, 取不到的代码)。每只证券一次调用。"""
    frames, failed = [], []
    for p, got in fmp.get_many("earnings", [{"symbol": s, "limit": str(limit)} for s in symbols]):
        if got is None:
            failed.append(p["symbol"])
        elif got:
            frames.append(earning_rows(symbols[p["symbol"]], got))
    return _concat(frames), sorted(failed)


def fetch_calendar(fmp: FmpClient, first: date, last: date) -> list[dict]:
    """first..last 之间全市场的公告（原样）。一次调用。"""
    return fmp.get("earnings-calendar", **{"from": first.isoformat(), "to": last.isoformat()})


def calendar_rows(got: list[dict], symbols: dict[str, int]) -> pd.DataFrame:
    """财报日历 -> earnings 表的行，只留在跟踪的证券。纯函数。"""
    by_symbol: dict[str, list[dict]] = {}
    for x in got:
        if x.get("symbol") in symbols:
            by_symbol.setdefault(x["symbol"], []).append(x)
    return _concat([earning_rows(symbols[s], rows) for s, rows in by_symbol.items()])


def earning_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """一只证券的公告 -> earnings 表的行。纯函数。实际 EPS 为空的（还没公告）不要；同一天几行的留最后一行。"""
    d = pd.DataFrame(rows)
    if d.empty or "date" not in d:
        return pd.DataFrame(columns=COLUMNS)
    num = lambda c: pd.to_numeric(d[c], errors="coerce") if c in d else pd.Series(float("nan"), index=d.index)   # noqa: E731
    out = pd.DataFrame({"sid": sid, "announce_date": pd.to_datetime(d["date"], errors="coerce"), "period_end": pd.NaT,
                        "when": None, "eps_actual": num("epsActual"), "eps_estimate": num("epsEstimated"),
                        "revenue_actual": num("revenueActual"), "revenue_estimate": num("revenueEstimated")})
    out = out[out["announce_date"].notna() & out["eps_actual"].notna()]
    out = out.drop_duplicates("announce_date", keep="last").sort_values("announce_date")
    out["known_date"] = [known_after(d.date()) for d in out["announce_date"]]
    out["known_date"] = pd.to_datetime(out["known_date"])
    return out[COLUMNS].reset_index(drop=True)


def known_after(announce: date) -> date:
    """公告日后第 2 个交易日。"""
    return cal.next_session(cal.next_session(announce))


def _concat(frames: list[pd.DataFrame]) -> pd.DataFrame:
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
