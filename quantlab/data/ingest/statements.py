"""财务报表：三张表合成一行一期，定"何时可知"，管版本。

时点规则（PRD 5.3 节，从旧 qf/data/fundamentals.py 搬来）：
- 一期财报可知的日子 = 三张表里最晚的 SEC 接收时间（acceptedDate，美东）之后的第一个收盘：
  16:00 以前接收的是当天（当天是交易日的话），16:00 及以后的顺延到下一个交易日。
- FMP 有 10–20% 的接收时间是占位值（离报告期末不到 10 天，通常就等于期末）。这种用
  "报告期末 + 45 天（季报）或 + 90 天（年报）"代替，并标记 known_imputed。
- 版本：同一个报告期第一次入库是版本 1。之后 FMP 的数字变了，追加一行版本 +1，known_date 是我们发现变化的那天。
  旧版本永不删改。装载历史时所有报表都是版本 1：回填的历史里看不到重述，这是已知的偏差。
"""
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from quantlab.contracts.schemas import STATEMENT_ITEMS, TABLES
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient

PLACEHOLDER_DAYS = 10                    # 接收时间离报告期末不到 10 天 = 占位值
IMPUTE_DAYS = {"Q": 45, "A": 90}
PERIOD = {"Q": "quarter", "A": "annual"}
ENDPOINTS = {"income": "income-statement", "balance": "balance-sheet-statement", "cashflow": "cash-flow-statement"}
COLUMNS = list(TABLES["statements"].columns)

FIELD_MAP = {                            # 我们的列名 <- (哪张表, FMP 的字段名)。2026-11-18 对着真实返回核对过
    "revenue": ("income", "revenue"), "cost_of_revenue": ("income", "costOfRevenue"),
    "gross_profit": ("income", "grossProfit"), "operating_income": ("income", "operatingIncome"),
    "pretax_income": ("income", "incomeBeforeTax"), "income_tax": ("income", "incomeTaxExpense"),
    "net_income": ("income", "netIncome"), "ebitda": ("income", "ebitda"),
    "interest_expense": ("income", "interestExpense"), "rd_expense": ("income", "researchAndDevelopmentExpenses"),
    "sga_expense": ("income", "sellingGeneralAndAdministrativeExpenses"),
    "eps_diluted": ("income", "epsDiluted"), "shares_diluted": ("income", "weightedAverageShsOutDil"),
    "total_assets": ("balance", "totalAssets"), "total_current_assets": ("balance", "totalCurrentAssets"),
    "cash_and_equivalents": ("balance", "cashAndCashEquivalents"), "receivables": ("balance", "netReceivables"),
    "inventory": ("balance", "inventory"), "goodwill_intangibles": ("balance", "goodwillAndIntangibleAssets"),
    "total_liabilities": ("balance", "totalLiabilities"),
    "total_current_liabilities": ("balance", "totalCurrentLiabilities"),
    "short_term_debt": ("balance", "shortTermDebt"), "long_term_debt": ("balance", "longTermDebt"),
    "total_debt": ("balance", "totalDebt"), "total_equity": ("balance", "totalStockholdersEquity"),
    "minority_interest": ("balance", "minorityInterest"), "retained_earnings": ("balance", "retainedEarnings"),
    "cfo": ("cashflow", "netCashProvidedByOperatingActivities"), "capex": ("cashflow", "capitalExpenditure"),
    "fcf": ("cashflow", "freeCashFlow"), "depreciation": ("cashflow", "depreciationAndAmortization"),
    "stock_comp": ("cashflow", "stockBasedCompensation"), "dividends_paid": ("cashflow", "commonDividendsPaid"),
    "buybacks": ("cashflow", "commonStockRepurchased"),
}
assert set(FIELD_MAP) == set(STATEMENT_ITEMS)


def fetch(fmp: FmpClient, symbols: dict[str, int], freq: str = "Q", limit: int = 16) -> tuple[pd.DataFrame, list[str]]:
    """每只证券最近 limit 期的三张表，合成 statements 的行（版本都先记 1）。每只证券三次调用。
    返回 (行, 取不到的代码)。"""
    raw: dict[str, dict[str, list]] = {s: {} for s in symbols}
    failed = set()
    for kind, endpoint in ENDPOINTS.items():
        params = [{"symbol": s, "period": PERIOD[freq], "limit": str(limit)} for s in symbols]
        for p, got in fmp.get_many(endpoint, params):
            if got is None:
                failed.add(p["symbol"])
            else:
                raw[p["symbol"]][kind] = got
    frames = [transform(symbols[s], freq, r.get("income", []), r.get("balance", []), r.get("cashflow", []))
              for s, r in raw.items() if s not in failed]
    frames = [f for f in frames if len(f)]
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
    return out, sorted(failed)


def transform(sid: int, freq: str, income: list, balance: list, cashflow: list) -> pd.DataFrame:
    """三张表按报告期末对齐，合成一行一期。只有三张表都有的期才要。纯函数。"""
    frames = {}
    for kind, rows in (("income", income), ("balance", balance), ("cashflow", cashflow)):
        if not rows:
            return pd.DataFrame(columns=COLUMNS)
        f = pd.DataFrame(rows)
        f = f[f["date"].notna()].drop_duplicates("date").set_index("date")
        frames[kind] = f
    periods = frames["income"].index.intersection(frames["balance"].index).intersection(frames["cashflow"].index)
    if periods.empty:
        return pd.DataFrame(columns=COLUMNS)
    periods = periods.sort_values()
    out = pd.DataFrame({"period_end": pd.to_datetime(periods)}, index=periods)
    for col, (kind, field) in FIELD_MAP.items():
        f = frames[kind].reindex(periods)
        out[col] = pd.to_numeric(f[field], errors="coerce") if field in f else np.nan
    inc = frames["income"].reindex(periods)
    out["fiscal_year"] = pd.to_numeric(inc.get("fiscalYear"), errors="coerce").astype("Int32")
    out["fiscal_period"] = inc.get("period")
    out["currency"] = inc.get("reportedCurrency")

    accepted = pd.concat([pd.to_datetime(f.reindex(periods).get("acceptedDate"), errors="coerce", format="ISO8601")
                          for f in frames.values()], axis=1).max(axis=1)       # 三张表里最晚的
    gap = (accepted.dt.normalize() - out["period_end"]).dt.days
    imputed = accepted.isna() | (gap < PLACEHOLDER_DAYS)
    accepted = accepted.where(~imputed, out["period_end"] + pd.Timedelta(days=IMPUTE_DAYS[freq]))
    out["accepted_at"] = accepted
    out["known_imputed"] = imputed
    out["known_date"] = pd.to_datetime([known_session(ts.to_pydatetime()) for ts in accepted])
    out["sid"], out["freq"], out["version"] = sid, freq, 1
    return out[COLUMNS].reset_index(drop=True)


def known_session(accepted_at: datetime) -> date:
    """接收时间（美东）之后的第一个收盘：16:00 以前接收的是当天（当天是交易日的话），之后的顺延到下一个交易日。
    用纽交所的日历（契约 K5），所以数据范围之外的日子也算得出来。"""
    day = accepted_at.date()
    if accepted_at.time() >= time(16, 0):
        return cal.next_session(day)
    return day if cal.is_session(day) else cal.next_session(day)


def merge_versions(existing: pd.DataFrame, fresh: pd.DataFrame, day: date, tolerance: float = 1e-6) -> pd.DataFrame:
    """把新取到的报表并进已有的，返回要追加的行。纯函数。

    existing：statements 表里这些证券已有的行（所有版本）。fresh：transform 的结果（版本都是 1）。
    - 新的报告期：版本 1，known_date 用 transform 算出来的。
    - 已有的报告期，任何一个科目和已存的最新版本相差超过 tolerance（相对值），或者一边有值一边为空：
      追加一行，版本 +1，known_date = day（我们发现它变了的那天），其余照新取到的。
    - 没变：不写。"""
    if fresh.empty:
        return fresh
    key = ["sid", "freq", "period_end"]
    fresh = fresh.assign(period_end=pd.to_datetime(fresh["period_end"]))
    if existing.empty:
        return fresh.reset_index(drop=True)
    latest = (existing.assign(period_end=pd.to_datetime(existing["period_end"]))
              .sort_values("version").drop_duplicates(key, keep="last"))
    both = fresh.merge(latest[key + ["version", *STATEMENT_ITEMS]], on=key, how="left", suffixes=("", "_old"))
    is_new = both["version_old"].isna()
    new, old = both[STATEMENT_ITEMS].to_numpy(float), both[[f"{c}_old" for c in STATEMENT_ITEMS]].to_numpy(float)
    scale = np.maximum(np.abs(np.nan_to_num(old)), 1.0)
    differ = np.abs(np.nan_to_num(new) - np.nan_to_num(old)) > tolerance * scale
    differ |= np.isnan(new) != np.isnan(old)
    changed = ~is_new.to_numpy() & differ.any(axis=1)
    out = both[is_new.to_numpy() | changed].copy()
    restated = out["version_old"].notna()
    out.loc[restated, "version"] = out.loc[restated, "version_old"].astype(int) + 1
    out.loc[restated, "known_date"] = pd.Timestamp(day)
    return out[COLUMNS].reset_index(drop=True)


def overdue(statements: pd.DataFrame, sids: list[int], day: date, days: int = 100) -> list[int]:
    """哪些证券该有新财报了：最新一期的报告期末已经过去 days 天以上，或者一份财报都没有。"""
    latest = pd.to_datetime(statements[statements["freq"] == "Q"].groupby("sid")["period_end"].max())
    cut = pd.Timestamp(day) - timedelta(days=days)
    return [s for s in sids if s not in latest.index or latest[s] < cut]
