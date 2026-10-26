"""Import the research results (P6, P7, P10) into qf's store, once.

    python -m qf.data.importers.quant_stock_selection

No API calls: reads data/p6, data/p10, data/reference and P6's cached daily
prices. Takes ~1-2 minutes. Every dataset and its `known` rule is described
in qf/data/schema.py; the choices made here:

  * One company = one sid (P6's CIK). Each month the company's prices come
    from ONE listing (P6 step 3), so daily prices follow `listings`, and each
    day's return is computed inside that listing's own series.
  * Daily prices from 2015 on (P10 used the same files); look-backs for the
    2021-on study need 2 years at most.
  * Fundamentals' acceptance TIME matters: accepted after 16:00 New York time
    = usable from the next session's close.
  * `monthly.eligible` is qf's own, point in time; P6's (which looks one month
    ahead) goes to `p6_legacy` (design doc 10b).
  * Fundamentals and the 18 factors are recomputed with qf's own rules
    (qf/data/fundamentals.py) - the same code the monthly update uses, so
    history and new months agree. P6's values go to `p6_legacy` too;
    Data(universe="p6") swaps them back in to reproduce P5-P12.
  * Market cap and price come from P6 as rebuilt on 2026-10-26 (each quarter's
    cap moved from the close at the quarter end, not the month end - P6
    prices.py market_cap). `p6_legacy` keeps the panel P5-P12 ran on,
    monthly_panel_v1.parquet, market cap and price included, when it exists.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from qf import paths
from qf.calendar import Calendar
from qf.data import fundamentals as F
from qf.data.store import DataStore

P6 = paths.DATA / "p6"
P6_V1 = P6 / "monthly_panel_v1.parquet"     # the panel P5-P12 ran on (before the 10/26 market cap fix)
P10 = paths.DATA / "p10"
REFERENCE = paths.DATA / "reference"
PRICES = paths.DATA / "fmp_cache" / "historical-price-eod__dividend-adjusted"
FIRST_DAY = "2015-01-01"
MIN_STOCKS = 500                    # a session = a day with prices for at least this many companies
DAY_LOW, DAY_HIGH = -0.9, 3.0       # P7: a daily return outside is a data error
CLOSE = pd.Timedelta(hours=16)      # the New York close
RECENT_SESSIONS = 5                 # eligible: traded in the month's last 5 sessions
ABSURD_PRICE = 5e6                  # P6: adjusted price above this = data error
# P6 panel columns that are not known at the month end (or are P6's own
# flags built from them): they go to p6_legacy or nowhere.
FUTURE = ["ret_next", "ret_next_all30", "eligible", "delist", "ret_final", "ret_all30", "glitch", "in_study"]


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# listings and daily prices
# ---------------------------------------------------------------------------
def listings() -> pd.DataFrame:
    m = pd.read_parquet(P6 / "monthly_prices.parquet", columns=["month", "symbol", "cik", "last_trade", "delist"])
    return m.rename(columns={"cik": "sid", "symbol": "ticker"})


_OWNER: dict[str, dict[int, str]] = {}


def _init(owner: dict[str, dict[int, str]]) -> None:
    _OWNER.update(owner)


def _read_one(path: Path) -> pd.DataFrame | None:
    rows = json.loads(path.read_text())["data"] or []
    d = pd.DataFrame(rows, columns=["symbol", "date", "adjOpen", "adjHigh", "adjLow", "adjClose", "volume"])
    if d.empty:
        return None
    ticker = d["symbol"].iloc[0]
    owner = _OWNER.get(ticker)
    if not owner:
        return None
    d["date"] = pd.to_datetime(d["date"])
    d = d[d["date"] >= FIRST_DAY].sort_values("date").drop_duplicates("date")
    for c in ["adjOpen", "adjHigh", "adjLow", "adjClose", "volume"]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d[d["adjClose"] > 0]
    ret = d["adjClose"].pct_change(fill_method=None)
    d["ret"] = ret.where((ret > DAY_LOW) & (ret < DAY_HIGH))
    # Keep the days of the months in which THIS listing carries the company.
    month = (d["date"].dt.year * 12 + d["date"].dt.month - 1).to_numpy()
    d["sid"] = [owner.get(int(x)) for x in month]
    d = d[d["sid"].notna()]
    if d.empty:
        return None
    return pd.DataFrame({
        "sid": d["sid"].astype(str).to_numpy(), "date": d["date"].to_numpy(), "ticker": ticker,
        "adj_open": d["adjOpen"].astype("float64").to_numpy(), "adj_high": d["adjHigh"].astype("float64").to_numpy(),
        "adj_low": d["adjLow"].astype("float64").to_numpy(), "adj_close": d["adjClose"].astype("float64").to_numpy(),
        "volume": d["volume"].astype("float64").to_numpy(), "ret": d["ret"].astype("float64").to_numpy()})


def prices_daily(lst: pd.DataFrame) -> pd.DataFrame:
    recent = lst[lst["month"] >= pd.Period(FIRST_DAY, "M")]
    owner: dict[str, dict[int, str]] = {}
    ords = recent["month"].dt.year * 12 + recent["month"].dt.month - 1
    for t, o, s in zip(recent["ticker"], ords, recent["sid"]):
        owner.setdefault(t, {})[int(o)] = s
    files = sorted(PRICES.glob("from-2015-01-01_*.json"))
    with ProcessPoolExecutor(8, initializer=_init, initargs=(owner,)) as pool:
        parts = [p for p in pool.map(_read_one, files, chunksize=50) if p is not None]
    p = pd.concat(parts, ignore_index=True)
    # Two files for one listing would give duplicate days: keep one.
    return p.drop_duplicates(["sid", "date"]).sort_values(["date", "sid"]).reset_index(drop=True)


def calendar_from(prices: pd.DataFrame) -> Calendar:
    n = prices.groupby("date").size()
    return Calendar(n.index[n >= MIN_STOCKS])


def month_end_sessions(cal: Calendar, months: pd.Series) -> pd.Series:
    ends = cal.month_ends()
    by_month = pd.Series(ends, index=ends.to_period("M"))
    return months.map(by_month)


# ---------------------------------------------------------------------------
# monthly panel, legacy flags, securities, delistings
# ---------------------------------------------------------------------------
LEGACY_FUNDAMENTALS = F.FIELDS + ["period_end", "known_at", "source", "age_months"] + F.FACTORS[:16]


def monthly(cal: Calendar, st: pd.DataFrame, prices: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    def panel(name: str) -> pd.DataFrame:
        p = pd.read_parquet(P6 / name).drop(columns=["symbol"]).rename(columns={"cik": "sid"})
        p["month_end"] = month_end_sessions(cal, p["month"])
        return p[p["month_end"].notna()].copy()

    p = panel("monthly_panel.parquet")
    old = panel(P6_V1.name) if P6_V1.exists() else p
    legacy = old[["sid", "month", "month_end", "eligible", "glitch", "ret_next", "delist", "ret_final",
                  "mcap", "price", *LEGACY_FUNDAMENTALS]].copy()
    m = p.drop(columns=[c for c in FUTURE if c in p.columns])
    # qf's eligible: only what is known at the month end.
    sessions = cal.sessions()
    end_pos = np.searchsorted(sessions.to_numpy(), m["month_end"].to_numpy())
    recent_from = sessions.to_numpy()[np.maximum(end_pos - (RECENT_SESSIONS - 1), 0)]
    m["traded_recently"] = m["last_trade"].to_numpy() >= recent_from
    m["eligible"] = ((m["price"] >= 1) & m["mcap"].notna() & m["sector"].notna() & m["traded_recently"]
                     & (m["adj_close"] <= ABSURD_PRICE))
    # qf's fundamentals and factors, for every month (P6's are in legacy).
    m = m.drop(columns=[c for c in LEGACY_FUNDAMENTALS if c in m.columns]).reset_index(drop=True)
    pit = F.point_in_time(st, m[["sid", "month", "month_end"]])
    m = m.merge(pit.drop(columns="month_end"), on=["sid", "month"], how="left")
    m[F.FACTORS] = F.factors(m, prices)
    securities = (p.sort_values("month").groupby("sid")
                   .agg(ticker=("ticker", "last"), sector=("sector", "last"), industry=("industry", "last"),
                        exchange=("exchange", "last"), first_month=("month", "min"), last_month=("month", "max"))
                   .reset_index())
    names = pd.read_parquet(P6 / "universe.parquet", columns=["symbol", "companyName"]).drop_duplicates("symbol")
    securities = securities.merge(names.rename(columns={"symbol": "ticker", "companyName": "name"}),
                                  on="ticker", how="left")
    return m, legacy, securities


def delistings(lst: pd.DataFrame, cal: Calendar) -> pd.DataFrame:
    d = lst[lst["delist"] != ""].copy()
    # The session of the last trade (a trade before the calendar's start
    # counts as its first session).
    v = cal.sessions().to_numpy()
    i = np.searchsorted(v, pd.to_datetime(d["last_trade"]).to_numpy(), "right") - 1
    d["last_trade"] = v[np.maximum(i, 0)]
    d["kind"] = d["delist"]
    d["delist_return"] = np.where(d["kind"] == "forced", -0.30, 0.0)
    return d[["sid", "ticker", "month", "last_trade", "kind", "delist_return"]].drop_duplicates("sid", keep="last")


# ---------------------------------------------------------------------------
# statements and earnings
# ---------------------------------------------------------------------------
def known_session(cal: Calendar, stamps: pd.Series) -> pd.Series:
    """The session whose close is the first at or after the timestamp: a
    filing accepted at 16:30 is usable from the next session's close."""
    t = pd.to_datetime(stamps)
    day = t.dt.normalize()
    after_close = (t - day) > CLOSE
    v = cal.sessions().to_numpy()
    i = np.searchsorted(v, day.to_numpy(), "left") + after_close.to_numpy().astype(int)
    out = np.full(len(i), np.datetime64("NaT"), dtype="datetime64[ns]")
    ok = i < len(v)
    out[ok] = v[np.minimum(i, len(v) - 1)][ok]
    return pd.Series(out, index=stamps.index)


def statements(cal: Calendar) -> pd.DataFrame:
    s = pd.read_parquet(P6 / "statements.parquet").rename(columns={"cik": "sid", "date": "period_end", "symbol": "ticker"})
    s["known"] = known_session(cal, s["known_at"])
    return s[s["known"].notna()]


def earnings(cal: Calendar, lst: pd.DataFrame) -> pd.DataFrame:
    a = pd.read_parquet(P10 / "announcement_signals.parquet")
    a = a.rename(columns={"symbol": "ticker", "date": "announced", "SUE": "sue", "revenue": "rev_surprise",
                          "EAR": "ear", "epsActual": "eps_actual", "epsEstimated": "eps_estimated",
                          "revenueActual": "revenue_actual", "revenueEstimated": "revenue_estimated"})
    a["month"] = a["announced"].dt.to_period("M")
    by_month = lst[["ticker", "month", "sid"]].drop_duplicates(["ticker", "month"])
    a = a.merge(by_month, on=["ticker", "month"], how="left")
    latest = lst.sort_values("month").drop_duplicates("ticker", keep="last").set_index("ticker")["sid"]
    a["sid"] = a["sid"].fillna(a["ticker"].map(latest))
    a = a[a["sid"].notna()].copy()
    # Two share classes (GOOGL / GOOG) report the same announcement: keep the
    # one that carries the company that month.
    carrier = lst.set_index(["sid", "month"])["ticker"]
    a["carrier"] = [carrier.get((s, m)) == t for s, m, t in zip(a["sid"], a["month"], a["ticker"])]
    a = a.sort_values("carrier", ascending=False).drop_duplicates(["sid", "announced"])
    a["day0"] = cal.on_or_after_many(a["announced"])
    # P10: usable after the close of day0 + 1, strictly before the decision
    # session -> known at day0 + 2 with known <= as_of.
    a["known"] = cal.offset_many(a["known_after"], 1)
    a = a[a["known"].notna() & a["day0"].notna()]   # after the calendar ends: not yet usable
    cols = ["sid", "ticker", "announced", "day0", "known", "period_end", "eps_actual", "eps_estimated",
            "revenue_actual", "revenue_estimated", "sue", "rev_surprise", "ear", "price_before"]
    return a[cols].sort_values(["known", "sid"]).reset_index(drop=True)


def french() -> pd.DataFrame:
    f = pd.read_parquet(REFERENCE / "french_monthly.parquet")
    f["month"] = f.index.to_period("M")
    return f.reset_index(drop=True)


def main() -> None:
    store = DataStore()
    log(f"store: {store.root}")
    lst = listings()
    log(f"listings: {len(lst):,} company-months")
    prices = prices_daily(lst)
    cal = calendar_from(prices)
    prices = prices[prices["date"].isin(cal.sessions())]
    log(f"prices_daily: {len(prices):,} rows, {prices['sid'].nunique():,} companies; "
        f"calendar {cal.first:%Y-%m-%d} .. {cal.last:%Y-%m-%d}, {len(cal):,} sessions")
    store.write("calendar", pd.DataFrame({"date": cal.sessions()}), note=f">= {MIN_STOCKS} companies priced")
    store.write("prices_daily", prices, note="P6 daily cache, month's listing, from 2015")
    lst["month_end"] = month_end_sessions(cal, lst["month"])
    store.write("listings", lst[lst["month_end"].notna()][["sid", "month", "month_end", "ticker"]])
    st = statements(cal)
    store.write("statements", st, note="P6 statements, known = session after SEC acceptance")
    log(f"statements: {len(st):,}")
    m, legacy, sec = monthly(cal, st, prices)
    store.write("monthly", m, note="P6 prices / size without future columns; qf eligible, fundamentals, factors")
    store.write("p6_legacy", legacy, note="P6 eligible / glitch / ret_next / delist (look ahead), P6 fundamentals, market cap, price")
    store.write("securities", sec, note="today's sector / industry / exchange")
    log(f"monthly: {len(m):,} rows; eligible {m['eligible'].sum():,} vs P6 {legacy['eligible'].sum():,}")
    store.write("delistings", delistings(lst, cal))
    e = earnings(cal, lst)
    store.write("earnings", e, note="P10 announcements, known = day0 + 2 sessions")
    log(f"earnings: {len(e):,}")
    store.write("french", french())
    log(f"done. version {store.version()}")


if __name__ == "__main__":
    main()
