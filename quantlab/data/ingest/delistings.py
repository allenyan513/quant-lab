"""退市（delistings 表，算法看不到，只给评估和模拟用）。

规则（M1 文档 5.6 节）：一只在跟踪的证券连续 5 个交易日没有价格，而且今天的名单里也没有它了：
- securities.last_date 写成它最后一个有价格的日子；
- delistings 加一行：last_date 同上，known_date 也是那一天（架构文档 4.3 节）。
kind：FMP 的退市列表（delisted-companies）里有它，或者它的价格看起来是"死掉"的，算 delisted；否则算 acquired
（被收购的公司最后的价格一般稳在收购价上）。"死掉"沿用旧规则：退市前的收盘价低于 $1，或者最后 6 个月跌了一半以上。
价格不到 20 天、判断不了的算 unknown。

只有名单里没有、价格也断了才算：只是价格断了几天（停牌、FMP 漏数）不算，记一个问题让人看。
"""
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.data.fmp import FmpClient

COLUMNS = list(TABLES["delistings"].columns)
GAP_SESSIONS = 5
US_EXCHANGES = {"NASDAQ", "NYSE", "AMEX", "NYSE American", "NYSEArca", "NYSE Arca"}


def fetch_delisted(fmp: FmpClient, pages: int = 3) -> set[str]:
    """FMP 最近的退市列表（美国三大交易所的），代码的集合。一页 100 条，每天取前几页就够。"""
    out = set()
    for page in range(pages):
        got = fmp.get("delisted-companies", page=str(page), limit="100")
        if not got:
            break
        out |= {x["symbol"] for x in got if x.get("symbol") and (x.get("exchange") or "") in US_EXCHANGES}
    return out


def stale(last_price: pd.Series, sessions: list[date]) -> list[int]:
    """价格断了的证券：最后一个有价格的日子早于最近 GAP_SESSIONS 个交易日。纯函数。
    last_price：sid -> 最后一个有价格的日子。sessions：到今天为止的交易日（升序）。"""
    if len(sessions) < GAP_SESSIONS:
        return []
    cut = pd.Timestamp(sessions[-GAP_SESSIONS])
    return sorted(int(s) for s, d in last_price.items() if pd.Timestamp(d) < cut)


def kind_of(closes: pd.Series, in_fmp_list: bool) -> str:
    """一只证券最后的收盘价序列（按日期升序）-> acquired / delisted / unknown。纯函数。"""
    closes = closes.dropna()
    if len(closes) < 20:
        return "delisted" if in_fmp_list else "unknown"
    last = float(closes.iloc[-1])
    half_year = closes.iloc[-126:] if len(closes) >= 126 else closes
    dead = last < 1.0 or last < 0.5 * float(half_year.iloc[0])
    return "delisted" if dead or in_fmp_list else "acquired"


def delisting_rows(sids: list[int], prices: pd.DataFrame, fmp_list: set[str], symbol_of: dict[int, str]) -> pd.DataFrame:
    """要写的 delistings 行。prices：这些证券最后半年多的收盘价（sid、date、close）。纯函数。"""
    rows = []
    for sid in sids:
        p = prices[prices["sid"] == sid].sort_values("date")
        if p.empty:
            continue
        last = p["date"].iloc[-1]
        rows.append({"sid": sid, "last_date": last, "kind": kind_of(p["close"], symbol_of.get(sid) in fmp_list),
                     "known_date": last})
    return pd.DataFrame(rows, columns=COLUMNS)
