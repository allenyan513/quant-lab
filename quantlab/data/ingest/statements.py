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
    """三张表对齐，合成一行一期。只有三张表都有的期才要。纯函数。

    先按报告期末（date）对齐。对不上的，再按财年和季度（fiscalYear、period）对齐：FMP 有时三张表给同一期写了
    不同的期末（MSTR 2026 年三季度：利润表写 10-25，另两张写 09-30；ACM：利润表 09-30，另两张 10-02），
    只按日期对齐会把整期丢掉。这种期的报告期末取三张表里多数的那个日子，三个都不一样时取资产负债表的；
    三个日子相差超过 MAX_SPREAD_DAYS 的不算同一期。"""
    frames = {}
    for kind, rows in (("income", income), ("balance", balance), ("cashflow", cashflow)):
        if not rows:
            return pd.DataFrame(columns=COLUMNS)
        f = pd.DataFrame(rows)
        f = f[f["date"].notna()].drop_duplicates("date").set_index("date")
        frames[kind] = f
    groups = _align(frames)
    if not groups:
        return pd.DataFrame(columns=COLUMNS)
    groups.sort(key=lambda g: g["period_end"])
    ends = [g["period_end"] for g in groups]
    pick = {kind: [g[kind] for g in groups] for kind in frames}             # 每一期在每张表里是哪一行
    out = pd.DataFrame({"period_end": pd.to_datetime(ends)})
    for col, (kind, field) in FIELD_MAP.items():
        f = frames[kind].reindex(pick[kind])
        out[col] = pd.to_numeric(f[field], errors="coerce").to_numpy() if field in f else np.nan
    inc = frames["income"].reindex(pick["income"])
    out["fiscal_year"] = pd.to_numeric(inc.get("fiscalYear"), errors="coerce").astype("Int32").to_numpy()
    out["fiscal_period"] = inc["period"].to_numpy() if "period" in inc else None
    out["currency"] = inc["reportedCurrency"].to_numpy() if "reportedCurrency" in inc else None

    accepted = pd.concat([pd.to_datetime(frames[k].reindex(pick[k]).get("acceptedDate"), errors="coerce",
                                         format="ISO8601").reset_index(drop=True) for k in frames], axis=1).max(axis=1)
    gap = (accepted.dt.normalize() - out["period_end"]).dt.days                # 三张表里最晚的接收时间
    imputed = accepted.isna() | (gap < PLACEHOLDER_DAYS)
    accepted = accepted.where(~imputed, out["period_end"] + pd.Timedelta(days=IMPUTE_DAYS[freq]))
    out["accepted_at"] = accepted
    out["known_imputed"] = imputed
    out["known_date"] = pd.to_datetime([known_session(ts.to_pydatetime()) for ts in accepted])
    out["sid"], out["freq"], out["version"] = sid, freq, 1
    return out[COLUMNS].drop_duplicates("period_end").reset_index(drop=True)


MAX_SPREAD_DAYS = 45


def _align(frames: dict[str, pd.DataFrame]) -> list[dict]:
    """三张表里哪几行是同一期：[{"period_end", "income": 日期, "balance": 日期, "cashflow": 日期}]。"""
    kinds = list(frames)
    same = set(frames[kinds[0]].index)
    for k in kinds[1:]:
        same &= set(frames[k].index)
    groups = [{"period_end": d, **{k: d for k in kinds}} for d in same]
    keyed = {}
    for k, f in frames.items():
        rest = f[~f.index.isin(same)]
        if "fiscalYear" not in rest or "period" not in rest:
            return groups
        rest = rest[rest["fiscalYear"].notna() & rest["period"].notna()]
        rest = rest.assign(_k=rest["fiscalYear"].astype(str) + "-" + rest["period"].astype(str))
        keyed[k] = pd.Series(rest.index, index=rest["_k"]).groupby(level=0).first()
    common = set(keyed[kinds[0]].index)
    for k in kinds[1:]:
        common &= set(keyed[k].index)
    for key in sorted(common):
        dates = {k: keyed[k][key] for k in kinds}
        stamps = sorted(pd.Timestamp(d) for d in dates.values())
        if (stamps[-1] - stamps[0]).days > MAX_SPREAD_DAYS:
            continue
        values = list(dates.values())
        common_day = max(set(values), key=values.count)
        end = common_day if values.count(common_day) > 1 else dates["balance"]
        groups.append({"period_end": end, **dates})
    return groups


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
