"""The stock pool us_top3000_adv1m.

Rules (computed point-in-time on each rating date D, using only data up to the D-1 close):
1. Candidates: at D-1 a common stock, not an ADR, not yet delisted, with a close price on D-1.
2. Keep only one security per company (company_id): the one with the largest 60-day median turnover; if none has a
  median, compare turnover on D-1.
3. Stocks priced >= $1 and with a market cap are ranked by market cap (universe_rank).
4. in_universe = rank in the top 3,000 and 60-day median turnover >= $1 million (at least 20 of the 60 days must have
  trades, otherwise the median counts as unknown).

Two deliberate differences from the old rules (main.py _take_qc and ruler.py in legends/qc-lab):
1. Turnover uses the **raw price** x volume. The old data warehouse only had adjusted prices, so older days came out a
  bit low.
2. Ties are broken by sid order (sort by sid first, then rank(method="first"); the same when picking the most traded
  security of a company),
      which makes the result deterministic.
"""
from datetime import date

import pandas as pd

from quantlab.data.portal import DataPortal

NAME = "us_top3000_adv1m"
TOP_N = 3000
MIN_PRICE = 1.0
MIN_DOLLAR_VOLUME = 1e6
ADV_DAYS, ADV_MIN_DAYS = 60, 20

COLUMNS = ["symbol", "company_id", "price", "market_cap", "adv_60d", "universe_rank", "in_universe"]


def universe(portal: DataPortal, on: date) -> pd.DataFrame:
    """Candidate securities and the stock pool for rating date on. Row index sid (ascending).
    Columns: symbol (the external spelling), company_id, price (raw close on D-1), market_cap, adv_60d, universe_rank,
    in_universe.
    Uses only data before on (exclusive)."""
    p = portal.at(on)                                   # 00:00 of on: the last visible day is the trading day before on
    last = pd.Timestamp(p.visible_through)
    sec = p.securities()
    sec = sec[(sec["security_type"] == "common") & ~sec["is_adr"].astype(bool)]
    sec = sec[sec["last_date"].isna() | (sec["last_date"] >= last)]
    if sec.empty:
        return _empty()

    px = p.prices(sec.index, fields=("close", "volume"), bars=ADV_DAYS, adjust="raw").reset_index()
    px["dv"] = px["close"] * px["volume"]
    traded = px[px["volume"] > 0].groupby("sid")["dv"]
    adv = traded.median().where(traded.count() >= ADV_MIN_DAYS)          # fewer than 20 trading days: unknown
    today = px[(px["date"] == last) & px["close"].notna()].set_index("sid")   # only those with a close on D-1 count

    x = sec[["company_id"]].join(today[["close", "dv"]].rename(columns={"close": "price", "dv": "dv_last"}),
                                 how="inner")
    if x.empty:
        return _empty()
    x["adv_60d"] = adv.reindex(x.index)
    x["market_cap"] = p.market_cap(x.index)["market_cap"].reindex(x.index)

    # One security per company: the most traded one. Compare the 60-day median first, then the last day's turnover if
    # there is none; if still tied, by sid
    x["_liq"] = x["adv_60d"].fillna(x["dv_last"]).fillna(-1.0)
    x = (x.rename_axis("sid").reset_index()
         .sort_values(["_liq", "sid"], ascending=[False, True], kind="stable")
         .drop_duplicates("company_id", keep="first")
         .set_index("sid").sort_index())

    # Price >= $1 and with a market cap, ranked by market cap; ties by sid (already sorted by sid)
    ok = (x["price"] >= MIN_PRICE) & (x["market_cap"] > 0)
    rank = x.loc[ok, "market_cap"].rank(ascending=False, method="first")
    x["universe_rank"] = rank.reindex(x.index).astype("Int32")
    x["in_universe"] = ((x["universe_rank"] <= TOP_N).fillna(False) & (x["adv_60d"] >= MIN_DOLLAR_VOLUME)).astype(bool)
    x["symbol"] = p.symbols(x.index, "pub")
    x.index = x.index.astype("int32")
    return x[COLUMNS]


def _empty() -> pd.DataFrame:
    return pd.DataFrame({
        "symbol": pd.Series(dtype="object"), "company_id": pd.Series(dtype="object"),
        "price": pd.Series(dtype="float64"), "market_cap": pd.Series(dtype="float64"),
        "adv_60d": pd.Series(dtype="float64"), "universe_rank": pd.Series(dtype="Int32"),
        "in_universe": pd.Series(dtype="bool")}, index=pd.Index([], dtype="int32", name="sid"))
