"""The update: bring the store forward with FMP, the same way the importer
built it from P6 / P10. Run every trading day after 18:00 ET (FMP's end-of-
day prices are final by then); a month end's own work happens on the run
that first covers it.

    python -m qf data update --rate 250      # through the newest final day (final_day())
    python -m qf data update --through 2026-10-30

What a run does (each step mirrors a P6 / P10 rule):
  1. companies   every company priced in the store's last month, plus new
                 ones from the screener (new CIK = new company; a known CIK
                 under a new ticker = a ticker change, P6 step 3 - accepted
                 only once the old ticker has no prices in the window: the
                 screener alone missed GOOGL on 2026-10-27 and swapped
                 Alphabet to GOOG)
  2. prices      each company's dividend-adjusted prices from HEAL sessions
                 before the store's last one: those days are fetched again
                 and replaced, so a close FMP corrects the next day heals.
                 A new dividend re-bases FMP's WHOLE adjusted history, so the
                 stored series of that company is rescaled to the new base at
                 the overlap day - returns are always computed inside one
                 fetched series (P7 limits)
  3. calendar    new sessions = days with prices for 500+ companies
  4. month ends  for each month completed in the window: listing, market
                 cap (FMP's daily series at the month-end session), qf's
                 point-in-time eligible
  5. earnings    the earnings calendar; SUE = (actual - estimate) / the
                 close two sessions before day0 (P10); known at day0 + 2
  6. delistings  a company with no price in the window's last 5 sessions
                 and gone from the screener: forced if under $1 or down 50%
                 in 6 months (P6), else acquisition

  5b. statements only for companies that announced results after their
                 newest stored quarter (or are 4 months overdue - those are
                 asked at most once a week, OVERDUE_EVERY); a period
                 already stored keeps its first-seen numbers. Each new month
                 end then gets its TTM fundamentals and the 18 factors from
                 qf/data/fundamentals.py - the same code the importer used.
  7. caps check  each new month's $10B+ market caps that look wrong and have
                 no verdict in qf/data/cap_reviews.csv yet are printed for a
                 person to judge (qf/data/caps.py); nothing is dropped by itself
  8. price check daily closes that jump and come straight back, with no
                 verdict in qf/data/price_reviews.csv yet, are printed the
                 same way (qf/data/spikes.py)
  9. ETFs        SPY's whole dividend-adjusted history (etf_daily): the
                 market line every backtest is drawn against

The month-end `price` is the dividend-adjusted close, which for the latest
months is the real close to within the dividends paid since (it decides only
the $1 rule).
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, time as clock
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from qf.calendar import Calendar
from qf.data import caps, sizes, spikes
from qf.data import fundamentals as F
from qf.data.fmp import Client
from qf.data.importers.quant_stock_selection import (ABSURD_PRICE, DAY_HIGH, DAY_LOW, MIN_STOCKS,
                                                    RECENT_SESSIONS)
from qf.data.store import DataStore

EXCHANGES = ["NYSE", "NASDAQ", "AMEX"]
# P6's filters for what counts as a common stock (research/p06-data/universe.py).
NOT_COMMON_NAME = re.compile(r"warrant|when issued|\bpfd\b|preferred|depositary|\bunits?\b|"
                             r"\brights?\b|\bnotes?\b|debenture", re.IGNORECASE)
SHELL = "Shell Companies"                 # SPACs
NEW_COMPANY_HISTORY = 200             # days of prices fetched for a newly found company
EARNINGS_OVERLAP = 40                 # days before the last session: catch late-reported results
HEAL = 5                              # sessions fetched again each run (FMP corrects a close the next day)
DATA_READY = clock(18, 0)             # ET: FMP's end-of-day prices for that day are final by then
ET = ZoneInfo("America/New_York")
STATE = "update_state.json"           # in the store: when overdue statements were last asked
MAX_REVENUE_SURPRISE = 0.5            # P10: beyond +-50% = a definition mismatch, missing
ETFS = ("SPY",)                       # reference lines for the backtests (etf_daily), never in a universe
# The stored size_group column: P6's dollar groups, kept so every month of
# `monthly` uses one scheme. The research's size tiers are ranks (sizes.py).
SIZE_GROUPS = [(0, "micro (< $300M)"), (300e6, "small ($300M-2B)"), (2e9, "mid ($2-10B)"),
               (10e9, "large (> $10B)")]


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def final_day(now: datetime | None = None) -> pd.Timestamp:
    """The newest calendar day whose end-of-day prices are final (ET)."""
    now = now or datetime.now(ET)
    day = pd.Timestamp(now.date())
    return day if now.time() >= DATA_READY else day - pd.Timedelta(days=1)


# ---------------------------------------------------------------------------
# 1. companies
# ---------------------------------------------------------------------------
def screener(client: Client, tag: str) -> pd.DataFrame:
    rows = []
    for ex in EXCHANGES:
        rows += client.get("company-screener", cache_tag=tag, exchange=ex, country="US", isEtf="false",
                           isFund="false", isActivelyTrading="true", limit=10000) or []
    s = pd.DataFrame(rows)
    return s.drop_duplicates("symbol") if len(s) else s


def plain_ticker(t: str) -> bool:
    """Common stock tickers: no class suffix dots / dashes (units, warrants)."""
    return isinstance(t, str) and t.isalpha() and t.isupper()


def companies(store: DataStore, client: Client, last_month: pd.Period, limit: int | None = None, tag: str = ""):
    """(sid, ticker, is_new) to price, and the screener rows (today's
    sector / industry / market cap)."""
    lst = store.read("listings")
    current = lst[lst["month"] == last_month][["sid", "ticker"]].assign(is_new=False)
    scr = screener(client, tag)
    known_tickers = set(lst["ticker"])
    fresh = scr[~scr["symbol"].isin(known_tickers) & scr["symbol"].map(plain_ticker)]
    if limit is not None:
        current, fresh = current.head(limit), fresh.head(max(1, limit // 10))
    sec = store.read("securities")
    known_sid = set(sec["sid"])
    listed = set(scr["symbol"])
    current_ticker = current.set_index("sid")["ticker"]
    volume = scr.set_index("symbol")["avgVolume"] if "avgVolume" in scr.columns else pd.Series(dtype=float)
    add, renamed, others = [], {}, 0
    profiles = client.get_many("profile", [{"symbol": t} for t in fresh["symbol"]])
    for t, prof in zip(fresh["symbol"], profiles):
        p = (prof or [{}])[0] if isinstance(prof, list) else (prof or {})
        if p.get("isEtf") or p.get("isFund") or p.get("isAdr"):
            continue
        if p.get("industry") == SHELL or NOT_COMMON_NAME.search(p.get("companyName") or ""):
            continue                                       # as P6: no SPACs, no preferreds / warrants by name
        cik = str(p.get("cik") or "").zfill(10) if p.get("cik") else ""
        sid = cik if cik and cik.strip("0") else f"SYM-{t}"
        if sid in known_sid:
            # A known company under a new symbol: a ticker change only if its
            # current ticker is gone. Otherwise it is another security of the
            # same issuer - a preferred, a baby bond, units (AT&T's TBB,
            # Southern's SOJF share their parent's CIK) - and is skipped.
            # Several candidates: the most traded, as P6 chose.
            if current_ticker.get(sid) in listed:
                others += 1
                continue
            best = renamed.get(sid)
            if best is None or volume.get(t, 0) > volume.get(best, 0):
                renamed[sid] = t
        else:
            add.append({"sid": sid, "ticker": t, "is_new": True, "name": p.get("companyName"),
                        "sector": p.get("sector"), "industry": p.get("industry"),
                        "exchange": p.get("exchange")})
    out = current.copy()
    out.loc[out["sid"].isin(renamed), "ticker"] = out["sid"].map(renamed)
    new = pd.DataFrame(add, columns=["sid", "ticker", "is_new", "name", "sector", "industry", "exchange"])
    out = pd.concat([out, new[["sid", "ticker", "is_new"]]], ignore_index=True).drop_duplicates("sid")
    log(f"companies: {len(current):,} from the last month, {len(renamed)} ticker changes, {len(new)} new, "
        f"{others} other securities of known companies skipped")
    return out, scr, new


def confirm_renames(client: Client, todo: pd.DataFrame, before: pd.Series, start: pd.Timestamp,
                    through: pd.Timestamp) -> tuple[pd.DataFrame, list[str]]:
    """Undo the ticker changes whose old ticker still has prices after
    `start`: another share class of a company that is still trading (GOOGL /
    GOOG, CENTA / CENT on 2026-10-27, when the screener left the old one out).
    before: sid -> the ticker of the store's last month. Returns the fixed
    todo and the sids kept on their old ticker."""
    old = todo["sid"].map(before)
    moved = todo[~todo["is_new"] & old.notna() & (todo["ticker"] != old)]
    if moved.empty:
        return todo, []
    params = [{"symbol": before[s], "from": f"{start:%Y-%m-%d}", "to": f"{through:%Y-%m-%d}"} for s in moved["sid"]]
    got = client.get_many("historical-price-eod/dividend-adjusted", params)
    kept = [s for s, rows in zip(moved["sid"], got)
            if rows and any(pd.Timestamp(r["date"]) > start for r in rows)]
    todo = todo.copy()
    back = todo["sid"].isin(kept)
    todo.loc[back, "ticker"] = todo.loc[back, "sid"].map(before)
    return todo, kept


# ---------------------------------------------------------------------------
# 2-3. prices and calendar
# ---------------------------------------------------------------------------
def fetch_prices(client: Client, todo: pd.DataFrame, start: pd.Timestamp, through: pd.Timestamp) -> pd.DataFrame:
    params = []
    for t, new in zip(todo["ticker"], todo["is_new"]):
        frm = (through - pd.Timedelta(days=NEW_COMPANY_HISTORY)) if new else start
        params.append({"symbol": t, "from": f"{frm:%Y-%m-%d}", "to": f"{through:%Y-%m-%d}"})
    got = client.get_many("historical-price-eod/dividend-adjusted", params)
    parts = []
    for sid, t, rows in zip(todo["sid"], todo["ticker"], got):
        if not rows:
            continue
        d = pd.DataFrame(rows)
        d["date"] = pd.to_datetime(d["date"])
        d = d.sort_values("date").drop_duplicates("date")
        d = d[pd.to_numeric(d["adjClose"], errors="coerce") > 0]
        ret = d["adjClose"].astype(float).pct_change(fill_method=None)
        parts.append(pd.DataFrame({"sid": sid, "date": d["date"].to_numpy(), "ticker": t,
                                   "adj_open": d["adjOpen"].astype(float).to_numpy(),
                                   "adj_high": d["adjHigh"].astype(float).to_numpy(),
                                   "adj_low": d["adjLow"].astype(float).to_numpy(),
                                   "adj_close": d["adjClose"].astype(float).to_numpy(),
                                   "volume": pd.to_numeric(d["volume"], errors="coerce").astype(float).to_numpy(),
                                   "ret": ret.where((ret > DAY_LOW) & (ret < DAY_HIGH)).to_numpy()}))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def merge_prices(old: pd.DataFrame, new: pd.DataFrame, overlap: pd.Timestamp) -> tuple[pd.DataFrame, int]:
    """Append the new days; rescale each company's stored series to the new
    adjustment base at the overlap session."""
    o = old[old["date"] == overlap].set_index("sid")["adj_close"]
    n = new[new["date"] == overlap].set_index("sid")["adj_close"]
    ratio = (n / o).dropna()
    ratio = ratio[(ratio - 1).abs() > 1e-9]
    if len(ratio):
        f = old["sid"].map(ratio).fillna(1.0)
        for c in ("adj_open", "adj_high", "adj_low", "adj_close"):
            old[c] = old[c] * f
    fresh = new[(new["date"] > overlap) | ~new["sid"].isin(set(old["sid"]))]   # a new company: all of it
    # The first new day of a company already stored: its return from the
    # overlap close (inside the new series) is already in `ret`.
    merged = pd.concat([old, fresh], ignore_index=True)
    merged = merged.drop_duplicates(["sid", "date"], keep="last").sort_values(["date", "sid"])
    return merged.reset_index(drop=True), len(ratio)


# ---------------------------------------------------------------------------
# 4. month ends
# ---------------------------------------------------------------------------
def month_end_rows(prices: pd.DataFrame, cal: Calendar, month_end: pd.Timestamp, mcap: pd.Series,
                   sec: pd.DataFrame) -> pd.DataFrame:
    month = month_end.to_period("M")
    p = prices[(prices["date"].dt.to_period("M") == month) & (prices["date"] <= month_end)]
    g = p.sort_values("date").groupby("sid")
    m = pd.DataFrame({"ticker": g["ticker"].last(), "adj_close": g["adj_close"].last(),
                      "last_trade": g["date"].max(), "trading_days": g.size(),
                      "zero_volume_days": g["volume"].apply(lambda v: int((v == 0).sum())),
                      "dollar_volume": (p["adj_close"] * p["volume"].fillna(0)).groupby(p["sid"]).sum()})
    m["ret"] = np.expm1(np.log1p(p["ret"].fillna(0.0)).groupby(p["sid"]).sum())
    m["price"] = m["adj_close"]
    m["mcap"] = mcap.reindex(m.index)
    s = sec.set_index("sid")
    for c in ("sector", "industry", "exchange"):
        m[c] = s[c].reindex(m.index)
    sessions = cal.sessions().to_numpy()
    pos = np.searchsorted(sessions, np.datetime64(month_end, "ns"))
    recent_from = sessions[max(pos - (RECENT_SESSIONS - 1), 0)]
    m["traded_recently"] = m["last_trade"].to_numpy() >= recent_from
    m["eligible"] = ((m["price"] >= 1) & m["mcap"].notna() & m["sector"].notna() & m["traded_recently"]
                     & (m["adj_close"] <= ABSURD_PRICE))
    edges = [g_[0] for g_ in SIZE_GROUPS] + [np.inf]
    m["size_group"] = pd.cut(m["mcap"], edges, labels=[g_[1] for g_ in SIZE_GROUPS], right=False)
    m["month"], m["month_end"] = month, month_end
    return m.rename_axis("sid").reset_index()


def fetch_mcaps(client: Client, todo: pd.DataFrame, start: pd.Timestamp, through: pd.Timestamp) -> pd.DataFrame:
    params = [{"symbol": t, "from": f"{start:%Y-%m-%d}", "to": f"{through:%Y-%m-%d}"} for t in todo["ticker"]]
    got = client.get_many("historical-market-capitalization", params)
    rows = [(sid, r["date"], r.get("marketCap")) for sid, rs in zip(todo["sid"], got) for r in (rs or [])]
    m = pd.DataFrame(rows, columns=["sid", "date", "mcap"])
    m["date"] = pd.to_datetime(m["date"])
    m["mcap"] = pd.to_numeric(m["mcap"], errors="coerce")
    return m[m["mcap"] > 0]


def tier_edges(rows: pd.DataFrame) -> str:
    """One line for the update log: the market cap where each size tier ends
    among the month's eligible companies, as the research cuts them."""
    e = sizes.edges(rows.loc[rows["eligible"].fillna(False).astype(bool), "mcap"])
    return "size tiers end at " + ", ".join(
        f"{name} #{hi:,} {'-' if np.isnan(e[name]) else f'${e[name] / 1e9:,.1f}B'}"
        for name, (_, hi) in sizes.TIERS.items())


def mcap_at(m: pd.DataFrame, day: pd.Timestamp, max_days: int = 7) -> pd.Series:
    """Each company's market cap on `day`, or the latest within a week before."""
    x = m[(m["date"] <= day) & (m["date"] > day - pd.Timedelta(days=max_days))]
    return x.sort_values("date").groupby("sid")["mcap"].last()


# ---------------------------------------------------------------------------
# 5. earnings
# ---------------------------------------------------------------------------
def fetch_earnings(client: Client, start: pd.Timestamp, through: pd.Timestamp) -> pd.DataFrame:
    rows, a = [], start
    while a <= through:
        b = min(a + pd.Timedelta(days=60), through)
        rows += client.get("earnings-calendar", **{"from": f"{a:%Y-%m-%d}", "to": f"{b:%Y-%m-%d}"}) or []
        a = b + pd.Timedelta(days=1)
    e = pd.DataFrame(rows)
    if e.empty:
        return e
    e["date"] = pd.to_datetime(e["date"])
    return e[e["epsActual"].notna()].drop_duplicates(["symbol", "date"])


def earnings_rows(e: pd.DataFrame, prices: pd.DataFrame, cal: Calendar, lst: pd.DataFrame,
                  have: pd.DataFrame) -> pd.DataFrame:
    if e.empty:
        return e
    e = e.rename(columns={"symbol": "ticker", "date": "announced", "epsActual": "eps_actual",
                          "epsEstimated": "eps_estimated", "revenueActual": "revenue_actual",
                          "revenueEstimated": "revenue_estimated"})
    owner = lst.sort_values("month").drop_duplicates("ticker", keep="last").set_index("ticker")["sid"]
    e["sid"] = e["ticker"].map(owner)
    e = e[e["sid"].notna()].copy()
    # Two share classes report one announcement: keep the class that carries
    # the company (as the importer does).
    carrier = lst.sort_values("month").drop_duplicates("sid", keep="last").set_index("sid")["ticker"]
    e["_carrier"] = e["ticker"] == e["sid"].map(carrier)
    e = e.sort_values("_carrier", ascending=False).drop_duplicates(["sid", "announced"]).drop(columns="_carrier")
    e["day0"] = cal.on_or_after_many(e["announced"])
    e["known"] = cal.offset_many(e["day0"].fillna(cal.last), 2).where(e["day0"].notna())
    e = e[e["known"].notna() & (e["known"] <= cal.last)]
    old = set(zip(have["sid"], have["announced"]))
    e = e[[(s, a) not in old for s, a in zip(e["sid"], e["announced"])]]
    recent = prices[prices["date"] >= e["day0"].min() - pd.Timedelta(days=30)]
    close = recent.pivot(index="date", columns="sid", values="adj_close")
    ret = recent.pivot(index="date", columns="sid", values="ret")
    market = ret.mean(axis=1)
    before = cal.offset_many(e["day0"], -2)
    e["price_before"] = [close.at[d, s] if (d in close.index and s in close.columns) else np.nan
                         for d, s in zip(before, e["sid"])]
    e["sue"] = (e["eps_actual"] - e["eps_estimated"]) / e["price_before"]
    rev = e["revenue_actual"] / e["revenue_estimated"].where(e["revenue_estimated"] > 0) - 1
    e["rev_surprise"] = rev.where(rev.abs() <= MAX_REVENUE_SURPRISE)
    ears = []
    for s, d0 in zip(e["sid"], e["day0"]):
        try:
            days = [cal.offset(d0, k) for k in (-1, 0, 1)]
        except KeyError:
            days = []
        if s in ret.columns and days and all(d in ret.index for d in days):
            ears.append(float(np.prod([1 + ret.at[d, s] for d in days]) - np.prod([1 + market[d] for d in days])))
        else:
            ears.append(np.nan)
    e["ear"] = ears
    e["period_end"] = pd.NaT
    cols = ["sid", "ticker", "announced", "day0", "known", "period_end", "eps_actual", "eps_estimated",
            "revenue_actual", "revenue_estimated", "sue", "rev_surprise", "ear", "price_before"]
    return e[cols]


# ---------------------------------------------------------------------------
# 5b. statements
# ---------------------------------------------------------------------------
OVERDUE_DAYS = 120       # no new quarter for this long: ask anyway ...
OVERDUE_EVERY = 7        # ... at most once in this many days (a daily update would ask the same ones daily)
STATEMENT_LIMITS = {"quarter": 4, "annual": 2}


def statement_candidates(todo: pd.DataFrame, st: pd.DataFrame, earnings: pd.DataFrame,
                         through: pd.Timestamp, ask_overdue: bool = True) -> tuple[pd.Index, pd.Index]:
    """Which companies may have a NEW quarterly / annual statement: they
    announced results after their newest stored quarter, or it is overdue
    (only when `ask_overdue`). A company whose 10-Q is not out yet is simply
    asked again on a later run."""
    sids = pd.Index(todo["sid"])
    q = st[st["kind"] == "quarter"]
    lq = q.groupby("sid")["period_end"].max().reindex(sids)
    lq_known = pd.to_datetime(q.groupby("sid")["known"].max().reindex(sids))
    la = st[st["kind"] == "annual"].groupby("sid")["period_end"].max().reindex(sids)
    le = earnings.groupby("sid")["announced"].max().reindex(sids)
    # Results announced AFTER the newest stored quarter became known = a new
    # quarter (an announcement before its own 10-Q is not).
    reported = (le > lq_known) | (lq.isna() & le.notna())
    overdue = (lq.isna() | ((through - lq).dt.days > OVERDUE_DAYS)) & ask_overdue
    need_q = reported | overdue
    need_a = need_q & (la.isna() | ((through - la).dt.days > 365))
    return sids[need_q.to_numpy()], sids[need_a.to_numpy()]


def fetch_statements(client: Client, todo: pd.DataFrame, need: dict[str, pd.Index], cal: Calendar,
                     tag: str) -> pd.DataFrame:
    ticker = todo.set_index("sid")["ticker"]
    parts = []
    for kind, sids in need.items():
        for sid, answers in zip(sids, _answers(client, [ticker[s] for s in sids], kind, tag)):
            parts.append(F.statements_from_fmp(sid, ticker[sid], kind, answers))
    parts = [p for p in parts if len(p)]
    return F.clean_statements(pd.concat(parts, ignore_index=True), cal) if parts else pd.DataFrame()


def _answers(client: Client, tickers: list[str], kind: str, tag: str) -> list[dict]:
    got = {ep: client.get_many(ep, [{"symbol": t, "period": kind, "limit": STATEMENT_LIMITS[kind]}
                                    for t in tickers], cache_tag=tag) for ep in F.STATEMENTS}
    return [{ep: got[ep][i] for ep in F.STATEMENTS} for i in range(len(tickers))]


def merge_statements(old: pd.DataFrame, new: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Append periods not seen before. A period already stored keeps its
    first-seen numbers: what was known then, not a later restatement."""
    if new.empty:
        return old, 0
    key = ["sid", "kind", "period_end"]
    seen = set(map(tuple, old[key].astype(str).to_numpy()))
    fresh = new[[tuple(r) not in seen for r in new[key].astype(str).to_numpy()]]
    return pd.concat([old, fresh], ignore_index=True), len(fresh)


def with_fundamentals(rows: pd.DataFrame, monthly: pd.DataFrame, st: pd.DataFrame,
                      prices: pd.DataFrame) -> pd.DataFrame:
    """A new month end's rows + the fundamentals known then + the 18 factors
    (which look back 12 months, so the stored months before are used)."""
    pit = F.point_in_time(st, rows[["sid", "month", "month_end"]])
    rows = rows.drop(columns=[c for c in pit.columns if c in rows.columns and c not in ("sid", "month", "month_end")])
    rows = rows.merge(pit.drop(columns="month_end"), on=["sid", "month"], how="left")
    month = rows["month"].iloc[0]
    hist = monthly[(monthly["month"] >= month - 12) & (monthly["month"] < month)]
    both = pd.concat([hist, rows], ignore_index=True)
    recent = prices[prices["date"] >= rows["month_end"].iloc[0] - pd.Timedelta(days=400)]
    f = F.factors(both, recent)
    rows[F.FACTORS] = f.iloc[len(hist):].to_numpy()
    return rows


# ---------------------------------------------------------------------------
# 6. delistings
# ---------------------------------------------------------------------------
def delisted(prices: pd.DataFrame, cal: Calendar, candidates: pd.Index, active: set[str],
             have: pd.DataFrame) -> pd.DataFrame:
    recent = set(prices.loc[prices["date"] >= cal.offset(cal.last, -(RECENT_SESSIONS - 1)), "sid"])
    gone = [s for s in candidates if s not in recent and s not in active and s not in set(have["sid"])]
    rows = []
    for s in gone:
        p = prices[prices["sid"] == s].sort_values("date")
        if p.empty:
            continue
        last = p.iloc[-1]
        six = p[p["date"] <= last["date"] - pd.Timedelta(days=182)]
        r6 = last["adj_close"] / six["adj_close"].iloc[-1] - 1 if len(six) else np.nan
        forced = (last["adj_close"] < 1) or (pd.notna(r6) and r6 <= -0.5)
        rows.append({"sid": s, "ticker": last["ticker"], "month": last["date"].to_period("M"),
                     "last_trade": last["date"], "kind": "forced" if forced else "acquisition",
                     "delist_return": -0.30 if forced else 0.0})
    return pd.DataFrame(rows, columns=["sid", "ticker", "month", "last_trade", "kind", "delist_return"])


# ---------------------------------------------------------------------------
# 9. reference ETFs
# ---------------------------------------------------------------------------
def fetch_etfs(client: Client, cal: Calendar, symbols: tuple[str, ...] = ETFS) -> pd.DataFrame:
    """Each ETF's WHOLE dividend-adjusted history over the calendar, fetched
    again every run: one series per request (~1 MB), so the stored series
    always has one adjustment base and needs no rescaling (step 2)."""
    got = client.get_many("historical-price-eod/dividend-adjusted",
                          [{"symbol": s, "from": f"{cal.first:%Y-%m-%d}", "to": f"{cal.last:%Y-%m-%d}"}
                           for s in symbols])
    parts = []
    for s, rows in zip(symbols, got):
        if not rows:
            raise RuntimeError(f"FMP returned no prices for the reference ETF {s}")
        d = pd.DataFrame(rows)
        d["date"] = pd.to_datetime(d["date"])
        d = d.sort_values("date").drop_duplicates("date")
        close = pd.to_numeric(d["adjClose"], errors="coerce")
        parts.append(pd.DataFrame({"symbol": s, "date": d["date"].to_numpy(), "adj_close": close.to_numpy()}))
    out = pd.concat(parts, ignore_index=True)
    return out[out["adj_close"] > 0].sort_values(["symbol", "date"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
def update(store: DataStore | None = None, through=None, client: Client | None = None,
           limit: int | None = None, min_stocks: int = MIN_STOCKS) -> dict:
    """limit / min_stocks: a smoke test on a few companies only."""
    store = store or DataStore()
    client = client or Client()
    cal = Calendar(store.read("calendar")["date"])
    start = cal.last
    heal = cal.offset(start, -HEAL) if len(cal) > HEAL else cal.first
    through = pd.Timestamp(through or final_day()).normalize()
    if through <= start:
        log(f"store is already through {start:%Y-%m-%d}")
        return {"through": start, "new_sessions": 0}
    log(f"update {start:%Y-%m-%d} -> {through:%Y-%m-%d} (store {store.root}; prices again from {heal:%Y-%m-%d})")
    lst0 = store.read("listings")
    last_month = lst0["month"].max()
    tag = f"{through:%Y-%m-%d}"
    todo, scr, new_cos = companies(store, client, last_month, limit, tag)
    before = lst0[lst0["month"] == last_month].set_index("sid")["ticker"]
    todo, kept = confirm_renames(client, todo, before, start, through)
    if kept:
        log(f"companies: {len(kept)} ticker changes undone - the old ticker still trades "
            f"(another share class): {', '.join(before.reindex(kept))}")

    new_p = fetch_prices(client, todo, heal, through)
    log(f"prices: {len(new_p):,} rows for {new_p['sid'].nunique() if len(new_p) else 0:,} companies ({client.summary()})")
    counts = new_p[new_p["date"] > start].groupby("date")["sid"].nunique()
    sessions = counts.index[counts >= min_stocks]
    if len(sessions) == 0:
        log("no complete new session yet")
        return {"through": start, "new_sessions": 0}
    cal = Calendar(cal.sessions().append(sessions))
    new_p = new_p[new_p["date"].isin(cal.sessions())]                  # drop half-empty days
    prices, rescaled = merge_prices(store.read("prices_daily"), new_p, heal)
    log(f"calendar +{len(sessions)} sessions to {cal.last:%Y-%m-%d}; {rescaled:,} companies re-based for new dividends")

    sec = store.read("securities")
    if len(new_cos):
        add = new_cos.drop(columns="is_new").assign(first_month=cal.last.to_period("M"),
                                                    last_month=cal.last.to_period("M"))
        sec = pd.concat([sec, add], ignore_index=True).drop_duplicates("sid", keep="first")
    upd = scr.set_index("symbol")[["sector", "industry"]]
    tick = todo.set_index("sid")["ticker"]
    fill = sec["sid"].map(tick).map(upd["sector"])
    sec["sector"] = sec["sector"].fillna(fill)
    sec.loc[sec["sid"].isin(tick.index), "ticker"] = sec["sid"].map(tick)

    lst = store.read("listings")
    have = store.read("earnings")
    e = fetch_earnings(client, start - pd.Timedelta(days=EARNINGS_OVERLAP), cal.last)
    owners = pd.concat([lst, todo[["sid", "ticker"]].assign(month=cal.last.to_period("M"))], ignore_index=True)
    new_e = earnings_rows(e, prices, cal, owners, have)
    log(f"earnings: {len(new_e):,} new announcements known by {cal.last:%Y-%m-%d}")
    all_e = pd.concat([have, new_e], ignore_index=True)

    st = store.read("statements")
    state = read_state(store)
    swept = state.get("overdue_asked")
    ask_overdue = swept is None or (cal.last - pd.Timestamp(swept)).days >= OVERDUE_EVERY
    need_q, need_a = statement_candidates(todo, st, all_e, cal.last, ask_overdue)
    new_st = fetch_statements(client, todo, {"quarter": need_q, "annual": need_a}, cal, tag)
    st, n_st = merge_statements(st, new_st)
    log(f"statements: asked {len(need_q):,} companies (quarterly) and {len(need_a):,} (annual), "
        f"{n_st:,} new periods{'' if ask_overdue else ' (overdue ones skipped: asked ' + str(swept) + ')'} "
        f"({client.summary()})")
    if ask_overdue:
        state["overdue_asked"] = f"{cal.last:%Y-%m-%d}"

    ends = [e for e in cal.month_ends() if e > start]
    monthly = store.read("monthly")
    if ends:
        # Not `caps`: that is the module, needed below for the suspects.
        mcaps = fetch_mcaps(client, todo, start - pd.Timedelta(days=10), ends[-1])
        log(f"market caps: {mcaps['sid'].nunique():,} companies ({client.summary()})")
        for e_ in ends:
            rows = month_end_rows(prices, cal, e_, mcap_at(mcaps, e_), sec)
            rows = with_fundamentals(rows, monthly, st, prices)
            m_ = rows["month"].iloc[0]
            monthly = pd.concat([monthly[monthly["month"] != m_], rows], ignore_index=True)
            lst = pd.concat([lst[lst["month"] != m_], rows[["sid", "month", "month_end", "ticker"]]],
                            ignore_index=True)
            log(f"month end {e_:%Y-%m-%d}: {len(rows):,} companies, {rows['eligible'].sum():,} eligible, "
                f"{(rows['eligible'] & (rows['mcap'] >= 10e9)).sum():,} at $10B+, "
                f"{rows['netIncome'].notna().mean():.0%} with fundamentals")
            log(tier_edges(rows))
            log(caps.describe(caps.suspects(monthly, m_), m_))

    dl_old = store.read("delistings")
    cand = monthly.loc[monthly["month"] == monthly["month"].max(), "sid"]
    active = set(todo.loc[todo["ticker"].isin(scr["symbol"]), "sid"])     # still listed today
    dl_new = delisted(prices, cal, pd.Index(cand), active, dl_old)
    log(f"delistings: {len(dl_new)} new")
    etfs = fetch_etfs(client, cal)
    log(f"ETFs: {', '.join(ETFS)} through {etfs['date'].max():%Y-%m-%d}")

    store.write("calendar", pd.DataFrame({"date": cal.sessions()}), note="extended by update")
    store.write("prices_daily", prices, note=f"updated through {cal.last:%Y-%m-%d}")
    store.write("listings", lst.sort_values(["month", "sid"]).reset_index(drop=True))
    store.write("monthly", monthly.sort_values(["month", "sid"]).reset_index(drop=True), note="month ends from update")
    store.write("securities", sec)
    if len(new_e):
        store.write("earnings", all_e.sort_values(["known", "sid"]))
    if n_st:
        store.write("statements", st, note=f"updated through {cal.last:%Y-%m-%d}")
    if len(dl_new):
        store.write("delistings", pd.concat([dl_old, dl_new], ignore_index=True))
    store.write("etf_daily", etfs, note=f"updated through {cal.last:%Y-%m-%d}")
    write_state(store, state)
    spiky = spikes.suspects(prices, since=heal, monthly=monthly)
    log(spikes.describe(spiky, heal))
    log(f"done: through {cal.last:%Y-%m-%d}, version {store.version()} ({client.summary()})")
    return {"through": cal.last, "new_sessions": len(sessions), "month_ends": ends,
            "earnings": len(new_e), "statements": n_st, "delistings": len(dl_new), "renames_undone": kept,
            "price_suspects": len(spiky), "fmp": client.summary()}


def read_state(store: DataStore) -> dict:
    f = store.root / STATE
    return json.loads(f.read_text()) if f.exists() else {}


def write_state(store: DataStore, state: dict) -> None:
    (store.root / STATE).write_text(json.dumps(state, indent=2, sort_keys=True))


def truncate(src: DataStore, dst: DataStore, at) -> None:
    """A copy of the store as it would have looked at the close of `at`:
    the starting point for replaying the update over a past month (the
    consistency check - design doc section 9)."""
    at = pd.Timestamp(at)
    cut = {"calendar": "date", "prices_daily": "date", "listings": "month_end", "monthly": "month_end",
           "earnings": "known", "statements": "known", "delistings": "last_trade", "p6_legacy": "month_end",
           "etf_daily": "date"}
    for name in src.names():
        df = src.read(name)
        if name in cut:
            df = df[pd.to_datetime(df[cut[name]]) <= at]
        dst.write(name, df, note=f"truncated at {at:%Y-%m-%d}")
