"""Earnings announcements: actual EPS and revenue and the estimates at announcement time (earnings table).

Sources:
- earnings: per security, full history (for loading and backfill). Each row has date (announcement date), epsActual,
  epsEstimated, revenueActual,
  revenueEstimated. Not yet announced (future days) have null actuals and are dropped.
- earnings-calendar: announcements of the whole market over a range of days (for the daily update, one call). Same
  fields.

FMP has no "before the open or after the close", so when is left empty, and the period end is missing too, so period_end
is left empty.
The known date is uniformly "the 2nd trading day after the announcement date": before or after the open, by that day's
close it is certainly public.
"""
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient

COLUMNS = list(TABLES["earnings"].columns)


def fetch_history(fmp: FmpClient, symbols: dict[str, int], limit: int = 120) -> tuple[pd.DataFrame, list[str]]:
    """The last limit announcements of each security. Returns (rows of earnings, codes that could not be fetched). One
    call per security."""
    frames, failed = [], []
    for p, got in fmp.get_many("earnings", [{"symbol": s, "limit": str(limit)} for s in symbols]):
        if got is None:
            failed.append(p["symbol"])
        elif got:
            frames.append(earning_rows(symbols[p["symbol"]], got))
    return _concat(frames), sorted(failed)


def fetch_calendar(fmp: FmpClient, first: date, last: date) -> list[dict]:
    """Announcements of the whole market between first..last (as is). One call."""
    return fmp.get("earnings-calendar", **{"from": first.isoformat(), "to": last.isoformat()})


def calendar_rows(got: list[dict], symbols: dict[str, int]) -> pd.DataFrame:
    """Earnings calendar -> rows of the earnings table, keeping only tracked securities. Pure function."""
    by_symbol: dict[str, list[dict]] = {}
    for x in got:
        if x.get("symbol") in symbols:
            by_symbol.setdefault(x["symbol"], []).append(x)
    return _concat([earning_rows(symbols[s], rows) for s, rows in by_symbol.items()])


def earning_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """One security's announcements -> rows of the earnings table. Pure function. Those with null actual EPS (not
    announced yet) are dropped; if several rows share a day keep the last."""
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
    """The 2nd trading day after the announcement date."""
    return cal.next_session(cal.next_session(announce))


def _concat(frames: list[pd.DataFrame]) -> pd.DataFrame:
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
