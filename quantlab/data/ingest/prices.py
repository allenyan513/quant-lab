"""日线价格、公司行为（拆股、分红）、市值。

价格只有一条路：历史接口 historical-price-eod/non-split-adjusted，每只证券一次调用，带日期范围。
每天对全部在跟踪的证券重取最近几个交易日，所以 FMP 事后的更正会自动进来，漏跑的日子也会自动补上。
（当天的报价接口 batch-quote 便宜得多，但盘后它给的可能是盘后的成交价，不是正式收盘价，所以不用它取价格。）

这个接口的坑（docs/milestones/M0-findings.md）：
- 返回的字段叫 adjOpen、adjHigh、adjLow、adjClose，名字带 adj，内容却是**不复权**的原始价。成交量也是原始的。
- 盘中就已经有"今天"这一行，是半截数据。所以调用方只在收盘之后才取当天的（update.py 里把关）。
- 一次最多 5,000 行；不带 from/to 只给最近 5 年。
"""
from datetime import date

import numpy as np
import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient, chunks, date_windows

PRICE_COLUMNS = ["sid", "date", "open", "high", "low", "close", "volume", "known_date"]
CAP_COLUMNS = ["sid", "date", "market_cap", "shares", "known_date"]
BAD_RETURN = (-0.9, 3.0)        # 没有拆股却一天跌九成以上或涨三倍以上：当作坏数据


# —— 价格 ——

def fetch_prices(fmp: FmpClient, symbols: dict[str, int], first: date, last: date) -> tuple[pd.DataFrame, list[str]]:
    """每只证券 first..last 的原始日线。symbols：FMP 的代码 -> sid。返回 (prices_daily 的行, 取不到的代码)。"""
    frames, failed = [], []
    for lo, hi in date_windows(first, last):
        params = [{"symbol": s, "from": lo.isoformat(), "to": hi.isoformat()} for s in symbols]
        for p, got in fmp.get_many("historical-price-eod/non-split-adjusted", params):
            if got is None:
                failed.append(p["symbol"])
            elif got:
                frames.append(price_rows(symbols[p["symbol"]], got))
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=PRICE_COLUMNS)
    return out, sorted(set(failed))


def price_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """一只证券的历史接口返回 -> prices_daily 的行。纯函数。
    没有收盘价、收盘价不是正数的行不要；不是交易日的行不要（FMP 给 USDE 混进了一串周末和节假日的报价，
    像是同名加密货币的）。开高低缺了的用收盘价补（FMP 偶尔只给收盘）。"""
    if not rows:
        return pd.DataFrame(columns=PRICE_COLUMNS)
    d = pd.DataFrame(rows)
    out = pd.DataFrame({
        "sid": sid, "date": pd.to_datetime(d["date"]),
        "open": pd.to_numeric(d.get("adjOpen"), errors="coerce"), "high": pd.to_numeric(d.get("adjHigh"), errors="coerce"),
        "low": pd.to_numeric(d.get("adjLow"), errors="coerce"), "close": pd.to_numeric(d.get("adjClose"), errors="coerce"),
        "volume": pd.to_numeric(d.get("volume"), errors="coerce")})
    out = out[(out["close"] > 0) & out["date"].map(lambda d: pd.notna(d) and cal.is_session(d.date()))]
    out = out.drop_duplicates("date")
    for col in ("open", "high", "low"):
        out[col] = out[col].where(out[col] > 0, out["close"])
    out["volume"] = out["volume"].clip(lower=0)
    out["known_date"] = out["date"]
    return out[PRICE_COLUMNS].sort_values("date").reset_index(drop=True)


def restated(old: pd.DataFrame, new: pd.DataFrame, tolerance: float = 1e-6) -> int:
    """重取的行里，有多少行的收盘价和已存的不一样（FMP 事后改过）。"""
    if old.empty or new.empty:
        return 0
    both = old.merge(new, on=["sid", "date"], suffixes=("_old", "_new"))
    return int(((both["close_old"] - both["close_new"]).abs() > tolerance * both["close_old"].abs()).sum())


# —— 拆股和分红 ——

def fetch_actions(fmp: FmpClient, symbols: dict[str, int], first: date, last: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """每只证券的全部拆股和分红，只留 first..last 之间的。每只证券两次调用。装载历史用。"""
    splits = [split_rows(symbols[p["symbol"]], got) for p, got in
              fmp.get_many("splits", [{"symbol": s} for s in symbols]) if got]
    dividends = [dividend_rows(symbols[p["symbol"]], got) for p, got in
                 fmp.get_many("dividends", [{"symbol": s} for s in symbols]) if got]
    return _between(splits, "date", first, last, ["sid", "date", "ratio", "known_date"]), \
        _between(dividends, "ex_date", first, last, ["sid", "ex_date", "amount", "known_date"])


def fetch_recent_actions(fmp: FmpClient, symbols: dict[str, int], first: date, last: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """first..last 之间全市场的拆股和分红（日历接口，各一次调用）。每日更新用。"""
    span = {"from": first.isoformat(), "to": last.isoformat()}
    s = [x for x in fmp.get("splits-calendar", **span) if x.get("symbol") in symbols]
    d = [x for x in fmp.get("dividends-calendar", **span) if x.get("symbol") in symbols]
    splits = [split_rows(symbols[sym], rows) for sym, rows in _by_symbol(s).items()]
    dividends = [dividend_rows(symbols[sym], rows) for sym, rows in _by_symbol(d).items()]
    return _between(splits, "date", first, last, ["sid", "date", "ratio", "known_date"]), \
        _between(dividends, "ex_date", first, last, ["sid", "ex_date", "amount", "known_date"])


def split_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """ratio = 拆股后股数 ÷ 拆股前股数 = numerator ÷ denominator（1 拆 4 是 4.0，10 合 1 是 0.1）。纯函数。"""
    d = pd.DataFrame(rows)
    num, den = pd.to_numeric(d.get("numerator"), errors="coerce"), pd.to_numeric(d.get("denominator"), errors="coerce")
    out = pd.DataFrame({"sid": sid, "date": pd.to_datetime(d["date"], errors="coerce"), "ratio": num / den})
    ok = out["date"].notna() & np.isfinite(out["ratio"]) & (out["ratio"] > 0) & (out["ratio"] != 1)
    out = out[ok].assign(date=lambda d: _to_session(d["date"])).drop_duplicates("date", keep="last")
    return out.assign(known_date=out["date"])


def dividend_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """amount 用 dividend 字段：除息日当时的每股金额（原始的）。adjDividend 是按后来的拆股调过的，不用。
    同一天有几笔分红的加在一起。纯函数。"""
    d = pd.DataFrame(rows)
    out = pd.DataFrame({"sid": sid, "ex_date": pd.to_datetime(d["date"], errors="coerce"),
                        "amount": pd.to_numeric(d.get("dividend"), errors="coerce")})
    out = out[out["ex_date"].notna() & (out["amount"] > 0)]
    out = out.assign(ex_date=_to_session(out["ex_date"]))
    out = out.groupby(["sid", "ex_date"], as_index=False)["amount"].sum()
    return out.assign(known_date=out["ex_date"])


def _to_session(days: pd.Series) -> pd.Series:
    """不是交易日的日子顺延到下一个交易日（FMP 偶尔把拆股记在休市的日子上，比如 2001-09-12）。"""
    return days.map(lambda d: d if pd.isna(d) or cal.is_session(d.date()) else pd.Timestamp(cal.next_session(d.date())))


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


# —— 市值 ——

def fetch_cap_history(fmp: FmpClient, symbols: dict[str, int], first: date, last: date) -> pd.DataFrame:
    """每只证券 first..last 每天的市值：列 sid、date、market_cap。每只证券一次调用（每段日期一次）。装载历史用。"""
    frames = []
    for lo, hi in date_windows(first, last):
        params = [{"symbol": s, "from": lo.isoformat(), "to": hi.isoformat()} for s in symbols]
        for p, got in fmp.get_many("historical-market-capitalization", params):
            if got:
                d = pd.DataFrame(got)
                frames.append(pd.DataFrame({"sid": symbols[p["symbol"]], "date": pd.to_datetime(d["date"]),
                                            "market_cap": pd.to_numeric(d["marketCap"], errors="coerce")}))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["sid", "date", "market_cap"])


def fetch_caps_today(fmp: FmpClient, symbols: dict[str, int]) -> pd.DataFrame:
    """全部证券现在的市值：列 sid、date、market_cap。一次 800 个代码，全市场约 7 次调用。每日更新用。"""
    rows = []
    for part in chunks(list(symbols), 800):
        for x in fmp.get("market-capitalization-batch", symbols=",".join(part)):
            if x.get("symbol") in symbols and x.get("marketCap"):
                rows.append({"sid": symbols[x["symbol"]], "date": x.get("date"), "market_cap": x["marketCap"]})
    out = pd.DataFrame(rows, columns=["sid", "date", "market_cap"])
    out["date"] = pd.to_datetime(out["date"])
    return out


def cap_rows(caps: pd.DataFrame, prices: pd.DataFrame, splits: pd.DataFrame, last_known: pd.DataFrame) -> pd.DataFrame:
    """把市值对上价格，得到 market_cap 表的行。纯函数。

    caps：FMP 给的 (sid, date, market_cap)，可以不全。prices：这些日子的原始收盘价 (sid, date, close)。
    splits：(sid, date, ratio)。last_known：每只证券此前最后一次已知的 (sid, date, shares)。
    规则：
    - FMP 给了市值的日子：用它，股本 = 市值 ÷ 收盘价。
    - 没给的日子（有价格）：股本沿用前一个已知的值，遇到拆股乘上拆股比例；市值 = 股本 × 收盘价。
    - 既没有市值、此前也没有已知股本的：不出这一行。
    只出有价格的日子。"""
    if prices.empty:
        return pd.DataFrame(columns=CAP_COLUMNS)
    px = prices[["sid", "date", "close"]].merge(caps, on=["sid", "date"], how="left")
    px["shares"] = (px["market_cap"] / px["close"]).where(px["market_cap"] > 0)
    # 三种行按 (sid, 日期, 先后) 排在一起：拆股事件、此前已知的股本、有价格的日子。同一天拆股排最前。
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
    # 股本往后沿用：已知的股本 ÷ 到那天为止的累计拆股比例，是一个不随拆股变的量；把它往后填，再乘回累计比例
    cum = x.groupby("sid")["ratio"].cumprod()
    base = (x["shares"] / cum).groupby(x["sid"]).ffill()
    x["shares"] = x["shares"].fillna(base * cum)
    x["market_cap"] = x["market_cap"].where(x["market_cap"] > 0, x["shares"] * x["close"])
    x = x[(x["_k"] == 2) & (x["market_cap"] > 0)]
    return x.assign(known_date=x["date"])[CAP_COLUMNS].reset_index(drop=True)
