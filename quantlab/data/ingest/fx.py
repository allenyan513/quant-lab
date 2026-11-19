"""汇率（fx_daily 表）：1 单位这种货币值多少美元。

statements 的金额是报表的币种（currency 列，约 3% 的公司不是美元），价格和市值是美元。M2 用这张表把财报金额换成美元。

来源：FMP 的外汇日线 historical-price-eod/light，代码写成 USD×××（1 美元换多少 ×××），存它的倒数。
不用 ×××USD：小币种只有两位有效数字（VNDUSD 是 0.000039）。外汇周末也有行，只留纽交所开市的日子。
可知日期 = 当天（当天收盘可知）。外汇的一天在美东 17:00 才结束，每日更新在 16:30 以后取，当天的值可能还会小变，
第二天重取最近 5 个交易日时以新的为准（和价格一样）。

覆盖 statements 里出现过的全部币种（不含美元）。新出现的币种从 FX_START 起取全部历史。
"""
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient, date_windows

COLUMNS = list(TABLES["fx_daily"].columns)
FX_START = date(2006, 1, 1)
ENDPOINT = "historical-price-eod/light"
# 一次调用最多 5,000 行。外汇每年的行数比股票多（有的货币周末也有行，一年最多约 365 行），
# 所以每段日期要按日历天算，比价格的分段短：date_windows 按一年 252 行换算，这里给 5,000 × 252 ÷ 366
WINDOW = 3400


def fetch(fmp: FmpClient, currencies: list[str], first: date, last: date) -> tuple[pd.DataFrame, list[str]]:
    """这些货币 first..last 的汇率。返回 (fx_daily 的行, 取不到的货币)。每种货币每段日期一次调用。"""
    frames, failed = [], set()
    for lo, hi in date_windows(first, last, WINDOW):
        params = [{"symbol": f"USD{c}", "from": lo.isoformat(), "to": hi.isoformat()} for c in currencies]
        for p, got in fmp.get_many(ENDPOINT, params):
            if got is None:
                failed.add(p["symbol"][3:])
            elif got:
                frames.append(fx_rows(p["symbol"][3:], got))
    frames = [f for f in frames if len(f)]
    out = pd.concat(frames, ignore_index=True).drop_duplicates(["currency", "date"]) if frames else \
        pd.DataFrame(columns=COLUMNS)
    return out, sorted(failed)


def fx_rows(currency: str, rows: list[dict]) -> pd.DataFrame:
    """一种货币的 USD××× 日线 -> fx_daily 的行（usd_per_unit = 1 ÷ price）。纯函数。
    不是交易日的、价格不是正数的不要。"""
    d = pd.DataFrame(rows)
    if d.empty or "date" not in d:
        return pd.DataFrame(columns=COLUMNS)
    price = pd.to_numeric(d.get("price", d.get("close")), errors="coerce")
    out = pd.DataFrame({"currency": currency, "date": pd.to_datetime(d["date"], errors="coerce"), "usd_per_unit": 1 / price})
    ok = out["date"].notna() & (price > 0)
    out = out[ok]
    out = out[[x.year >= 1960 and cal.is_session(x.date()) for x in out["date"]]]
    out = out.drop_duplicates("date").sort_values("date")
    return out.assign(known_date=out["date"])[COLUMNS].reset_index(drop=True)


def used_currencies(statements: pd.DataFrame) -> list[str]:
    """statements 里出现过的币种（不含美元、不含空值），排好序。statements 只要有 currency 列。"""
    c = statements["currency"].dropna().astype(str).str.upper().str.strip()
    return sorted(set(c[(c != "") & (c != "USD")]))
