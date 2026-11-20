"""股票池 us_top3000_adv1m（PRD 4.1 节；M2 文档第 3 节）。

规则（每个评级日 D 时点地算，只用 D−1 收盘为止的数据）：
1. 候选：D−1 时是普通股、不是 ADR、还没退市、D−1 有收盘价。
2. 一家公司（company_id）只留一只：60 天成交额中位数最大的；都没有中位数就比 D−1 当天的成交额。
3. 股价 ≥ $1、有市值的，按市值排名（universe_rank）。
4. in_universe = 排名前 3,000，并且 60 天成交额中位数 ≥ $100 万（这 60 天里至少 20 天有成交，否则中位数算作未知）。

和旧规则（legends/qc-lab 的 main.py _take_qc、ruler.py）有意的两处差别：
1. 成交额用**原始价** × 成交量。旧数据仓库只有复权价，老的日子会偏低一点。
2. 同分并列时按 sid 的先后（先按 sid 排序再 rank(method="first")；挑公司里成交最多的一只时也一样），
   保证结果确定。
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
    """评级日 on 的候选证券和股票池。行索引 sid（升序）。
    列：symbol（对外的写法）、company_id、price（D−1 原始收盘价）、market_cap、adv_60d、universe_rank、in_universe。
    只用 on 之前（不含）的数据。"""
    p = portal.at(on)                                   # on 的 00:00：最后可见的是 on 的前一个交易日
    last = pd.Timestamp(p.visible_through)
    sec = p.securities()
    sec = sec[(sec["security_type"] == "common") & ~sec["is_adr"].astype(bool)]
    sec = sec[sec["last_date"].isna() | (sec["last_date"] >= last)]
    if sec.empty:
        return _empty()

    px = p.prices(sec.index, fields=("close", "volume"), bars=ADV_DAYS, adjust="raw").reset_index()
    px["dv"] = px["close"] * px["volume"]
    traded = px[px["volume"] > 0].groupby("sid")["dv"]
    adv = traded.median().where(traded.count() >= ADV_MIN_DAYS)          # 成交不足 20 天：未知
    today = px[(px["date"] == last) & px["close"].notna()].set_index("sid")   # D−1 有收盘价的才算

    x = sec[["company_id"]].join(today[["close", "dv"]].rename(columns={"close": "price", "dv": "dv_last"}),
                                 how="inner")
    if x.empty:
        return _empty()
    x["adv_60d"] = adv.reindex(x.index)
    x["market_cap"] = p.market_cap(x.index)["market_cap"].reindex(x.index)

    # 一家公司只留一只：成交最多的。先比 60 天中位数，没有就比最后一天的成交额；再一样就按 sid
    x["_liq"] = x["adv_60d"].fillna(x["dv_last"]).fillna(-1.0)
    x = (x.rename_axis("sid").reset_index()
         .sort_values(["_liq", "sid"], ascending=[False, True], kind="stable")
         .drop_duplicates("company_id", keep="first")
         .set_index("sid").sort_index())

    # 股价 >= $1、有市值的，按市值排名；同分按 sid（已经按 sid 排好序）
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
