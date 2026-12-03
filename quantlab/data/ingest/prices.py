"""Daily price bars, corporate actions (splits, dividends), market cap.

Prices have only one path: the history endpoint historical-price-eod/non-split-adjusted, one call per security, with a
date range.
Every day it refetches the last few trading days for all tracked securities, so FMP's later corrections come in
automatically and missed days are filled automatically.
(The same-day quote endpoint batch-quote is much cheaper, but after hours it may give the after-hours trade price rather
than the official close, so it is not used for prices.)

Pitfalls of this endpoint:
- The fields are called adjOpen, adjHigh, adjLow, adjClose, with adj in the name, but the content is the **unadjusted**
  raw price. Volume is raw too.
- During the session there is already a row for "today", which is partial data. So the caller fetches the current day
  only after the close (guarded in update.py).
- At most 5,000 rows at a time; without from/to it gives only the last 5 years.
"""
from datetime import date

import numpy as np
import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient, date_windows

PRICE_COLUMNS = ["sid", "date", "open", "high", "low", "close", "volume", "known_date"]
CAP_COLUMNS = ["sid", "date", "market_cap", "shares", "known_date"]


# -- Prices --

def fetch_prices(fmp: FmpClient, symbols: dict[str, int], first: date, last: date) -> tuple[pd.DataFrame, list[str]]:
    """Raw daily bars of each security for first..last. symbols: FMP code -> sid. Returns (rows of prices_daily, codes
    that could not be fetched)."""
    frames, failed = [], []
    for lo, hi in date_windows(first, last):
        params = [{"symbol": s, "from": lo.isoformat(), "to": hi.isoformat()} for s in symbols]
        for p, got in fmp.get_many("historical-price-eod/non-split-adjusted", params):
            if got is None:
                failed.append(p["symbol"])
            elif got:
                frames.append(price_rows(symbols[p["symbol"]], got))
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=PRICE_COLUMNS)
    out = out[pd.to_datetime(out["date"]) <= pd.Timestamp(last)]      # FMP has served a row dated years ahead (#332 item 61)
    return out, sorted(set(failed))


def price_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """The history endpoint's response for one security -> rows of prices_daily. Pure function.
    Drop rows with no close or a non-positive close; drop rows that are not trading days (FMP mixed a run of weekend and
    holiday quotes into USDE,
    which looked like they belonged to a same-named cryptocurrency). Missing open/high/low are filled with the close
    (FMP occasionally gives only the close)."""
    if not rows:
        return pd.DataFrame(columns=PRICE_COLUMNS)
    d = pd.DataFrame(rows)
    out = pd.DataFrame({
        "sid": sid, "date": pd.to_datetime(d["date"]),
        "open": pd.to_numeric(d.get("adjOpen"), errors="coerce"), "high": pd.to_numeric(d.get("adjHigh"), errors="coerce"),
        "low": pd.to_numeric(d.get("adjLow"), errors="coerce"), "close": pd.to_numeric(d.get("adjClose"), errors="coerce"),
        "volume": pd.to_numeric(d.get("volume"), errors="coerce")})
    out = out[(out["close"] > 0) & out["date"].map(lambda d: pd.notna(d) and d >= CALENDAR_START and cal.is_session(d.date()))]
    out = out.drop_duplicates("date")
    for col in ("open", "high", "low"):
        out[col] = out[col].where(out[col] > 0, out["close"])
    out["volume"] = out["volume"].clip(lower=0)
    out["known_date"] = out["date"]
    return out[PRICE_COLUMNS].sort_values("date").reset_index(drop=True)


def restated(old: pd.DataFrame, new: pd.DataFrame, tolerance: float = 1e-6) -> int:
    """Among refetched rows, how many have a close different from the stored one (FMP changed it after the fact)."""
    if old.empty or new.empty:
        return 0
    both = old.merge(new, on=["sid", "date"], suffixes=("_old", "_new"))
    return int(((both["close_old"] - both["close_new"]).abs() > tolerance * both["close_old"].abs()).sum())


# -- Splits and dividends --

def fetch_actions(fmp: FmpClient, symbols: dict[str, int], first: date, last: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """All splits and dividends of each security, keeping only first..last. Two calls per security. Used when loading
    history."""
    splits = [split_rows(symbols[p["symbol"]], got) for p, got in
              fmp.get_many("splits", [{"symbol": s} for s in symbols]) if got]
    dividends = [dividend_rows(symbols[p["symbol"]], got) for p, got in
                 fmp.get_many("dividends", [{"symbol": s} for s in symbols]) if got]
    return _between(splits, "date", first, last, ["sid", "date", "ratio", "known_date"]), \
        _between(dividends, "ex_date", first, last, ["sid", "ex_date", "amount", "known_date"])


def fetch_recent_actions(fmp: FmpClient, symbols: dict[str, int], first: date, last: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Splits and dividends of the whole market between first..last (calendar endpoints, one call each). Used by the
    daily update."""
    span = {"from": first.isoformat(), "to": last.isoformat()}
    s = [x for x in fmp.get("splits-calendar", **span) if x.get("symbol") in symbols]
    d = [x for x in fmp.get("dividends-calendar", **span) if x.get("symbol") in symbols]
    splits = [split_rows(symbols[sym], rows) for sym, rows in _by_symbol(s).items()]
    dividends = [dividend_rows(symbols[sym], rows) for sym, rows in _by_symbol(d).items()]
    return _between(splits, "date", first, last, ["sid", "date", "ratio", "known_date"]), \
        _between(dividends, "ex_date", first, last, ["sid", "ex_date", "amount", "known_date"])


def split_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """ratio = shares after the split / shares before = numerator / denominator (a 1-for-4 split is 4.0, a 10-for-1
    reverse split is 0.1). Pure function."""
    d = pd.DataFrame(rows)
    num, den = pd.to_numeric(d.get("numerator"), errors="coerce"), pd.to_numeric(d.get("denominator"), errors="coerce")
    out = pd.DataFrame({"sid": sid, "date": pd.to_datetime(d["date"], errors="coerce"), "ratio": num / den})
    ok = out["date"].notna() & np.isfinite(out["ratio"]) & (out["ratio"] > 0) & (out["ratio"] != 1)
    out = out[ok].assign(date=lambda d: _to_session(d["date"])).dropna(subset=["date"]).drop_duplicates("date", keep="last")
    return out.assign(known_date=out["date"])


def dividend_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """amount uses the dividend field: the per-share amount at the time of the ex-date (raw). adjDividend is adjusted
    for later splits and is not used.
    Several dividends on the same day are added together. Pure function."""
    d = pd.DataFrame(rows)
    out = pd.DataFrame({"sid": sid, "ex_date": pd.to_datetime(d["date"], errors="coerce"),
                        "amount": pd.to_numeric(d.get("dividend"), errors="coerce")})
    out = out[out["ex_date"].notna() & (out["amount"] > 0)]
    out = out.assign(ex_date=_to_session(out["ex_date"])).dropna(subset=["ex_date"])
    out = out.groupby(["sid", "ex_date"], as_index=False)["amount"].sum()
    return out.assign(known_date=out["ex_date"])


# first trading day of the NYSE calendar; earlier corporate actions are not needed
CALENDAR_START = pd.Timestamp("1960-01-04")


def _to_session(days: pd.Series) -> pd.Series:
    """A non-trading day is rolled to the next trading day (FMP occasionally records a split on a closed day, e.g.
    2001-09-12).
    Days before the calendar starts (FMP has splits from 1954) become null, and the caller drops them."""
    def one(d):
        if pd.isna(d) or d < CALENDAR_START:
            return pd.NaT
        return d if cal.is_session(d.date()) else pd.Timestamp(cal.next_session(d.date()))
    return days.map(one)


def _by_symbol(rows: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for x in rows:
        out.setdefault(x["symbol"], []).append(x)
    return out


def _between(frames: list[pd.DataFrame], col: str, first: date, last: date, columns: list[str]) -> pd.DataFrame:
    if not frames:
        return pd.DataFrame(columns=columns)
    out = pd.concat(frames, ignore_index=True)
    return out[(out[col] >= pd.Timestamp(first)) & (out[col] <= pd.Timestamp(last))][columns].reset_index(drop=True)


# -- Market cap --

def fetch_cap_history(fmp: FmpClient, symbols: dict[str, int], first: date, last: date) -> pd.DataFrame:
    """Market cap of each security on each day for first..last: columns sid, date, market_cap. One call per security
    (one per date segment). Used when loading history and by the daily update."""
    frames = []
    for lo, hi in date_windows(first, last):
        params = [{"symbol": s, "from": lo.isoformat(), "to": hi.isoformat()} for s in symbols]
        for p, got in fmp.get_many("historical-market-capitalization", params):
            if got:
                d = pd.DataFrame(got)
                frames.append(pd.DataFrame({"sid": symbols[p["symbol"]], "date": pd.to_datetime(d["date"]),
                                            "market_cap": pd.to_numeric(d["marketCap"], errors="coerce")}))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["sid", "date", "market_cap"])


def cap_rows(caps: pd.DataFrame, prices: pd.DataFrame, splits: pd.DataFrame, last_known: pd.DataFrame) -> pd.DataFrame:
    """Match market cap to prices to get the rows of the market_cap table. Pure function.

    caps: (sid, date, market_cap) from FMP, may be incomplete. prices: raw closes for these days (sid, date, close).
    splits: (sid, date, ratio). last_known: the last known (sid, date, shares) of each security before this.
    Rules:
    - Days FMP gave a market cap: use it, shares = market cap / close.
    - Days it did not (with a price): shares carry over the previous known value, multiplied by the split ratio at a
      split; market cap = shares x close.
    - With neither a market cap nor an earlier known share count: no row.
    Only days with a price are produced."""
    if prices.empty:
        return pd.DataFrame(columns=CAP_COLUMNS)
    px = prices[["sid", "date", "close"]].merge(caps, on=["sid", "date"], how="left")
    px["shares"] = (px["market_cap"] / px["close"]).where(px["market_cap"] > 0)
    # The three kinds of rows are sorted together by (sid, date, order): split events, earlier known share counts, days
    # with a price. A split on the same day goes first.
    cols = ["sid", "date", "ratio", "close", "market_cap", "shares", "_k"]
    parts = [px.assign(_k=2, ratio=1.0)[cols]]
    if len(splits):
        parts.append(splits[["sid", "date", "ratio"]].assign(_k=0, close=np.nan, market_cap=np.nan, shares=np.nan)[cols])
    if len(last_known):
        parts.append(last_known[["sid", "date", "shares"]].assign(_k=1, ratio=1.0, close=np.nan, market_cap=np.nan)[cols])
    parts = [f.astype({"ratio": "float64", "close": "float64", "market_cap": "float64", "shares": "float64"})
             .assign(date=lambda d: pd.to_datetime(d["date"])) for f in parts]
    x = pd.concat(parts, ignore_index=True)
    x["date"] = pd.to_datetime(x["date"])
    x = x.sort_values(["sid", "date", "_k"], kind="stable")
    # Shares carry forward: known shares / cumulative split ratio up to that day is a quantity that does not change with
    # splits; fill it forward, then multiply the cumulative ratio back
    cum = x.groupby("sid")["ratio"].cumprod()
    base = (x["shares"] / cum).groupby(x["sid"]).ffill()
    x["shares"] = x["shares"].fillna(base * cum)
    x["market_cap"] = x["market_cap"].where(x["market_cap"] > 0, x["shares"] * x["close"])
    x = x[(x["_k"] == 2) & (x["market_cap"] > 0)]
    return x.assign(known_date=x["date"])[CAP_COLUMNS].reset_index(drop=True)
