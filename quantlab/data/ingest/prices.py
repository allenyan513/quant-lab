"""Daily price bars and market cap: QuantLab's rules on what the source returns.

Every day the update refetches the last few trading days for all tracked securities, so the source's later corrections
come in automatically and missed days are filled (restated counts the closes that changed). The current day is fetched
only after the close (guarded in update.py): during the session a source may already have a partial row for it.
Market cap: cap_rows carries the share count through splits, so a day the source has no cap for still gets one.
"""

import numpy as np
import pandas as pd

PRICE_COLUMNS = ["sid", "date", "open", "high", "low", "close", "volume", "known_date"]
CAP_COLUMNS = ["sid", "date", "market_cap", "shares", "known_date"]


# -- Prices --


def restated(old: pd.DataFrame, new: pd.DataFrame, tolerance: float = 1e-6) -> int:
    """Among refetched rows, how many have a close different from the stored one (FMP changed it after the fact)."""
    if old.empty or new.empty:
        return 0
    both = old.merge(new, on=["sid", "date"], suffixes=("_old", "_new"))
    return int(((both["close_old"] - both["close_new"]).abs() > tolerance * both["close_old"].abs()).sum())


# -- Splits and dividends --


# -- Market cap --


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
