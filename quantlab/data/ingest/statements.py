"""Financial statements: merge the three tables into one row per period, decide "when it became knowable", manage
versions.

Point-in-time rules (moved from the old qf/data/fundamentals.py):
- A period's statements become knowable on the first close after the latest SEC receipt time (acceptedDate, US Eastern)
  of the three tables:
  received before 16:00 means that day (if it is a trading day), received at 16:00 or later rolls to the next trading
  day.
- 10-20% of FMP's receipt times are placeholders (less than 10 days after the period end, usually equal to the period
  end). For these we use
  "period end + 45 days (quarterly) or + 90 days (annual)" instead, and mark known_imputed.
- Versions: the first time a period enters the store it is version 1. If FMP's numbers later change, append a row with
  version + 1, and known_date is the day we noticed the change.
  Old versions are never deleted or changed. When loading history all statements are version 1: restatements cannot be
  seen in the backfilled history, a known bias.
"""
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from quantlab.contracts.schemas import STATEMENT_ITEMS, TABLES
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient

# PLACEHOLDER_DAYS = 10                    # receipt time less than 10 days after the period end = placeholder
PLACEHOLDER_DAYS = 10
IMPUTE_DAYS = {"Q": 45, "A": 90}
PERIOD = {"Q": "quarter", "A": "annual"}
ENDPOINTS = {"income": "income-statement", "balance": "balance-sheet-statement", "cashflow": "cash-flow-statement"}
COLUMNS = list(TABLES["statements"].columns)

# FIELD_MAP = {                            # our column name <- (which table, FMP field name). Checked against real
# responses on 2026-11-18
FIELD_MAP = {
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
    """The three tables of each security for the last limit periods, merged into rows of statements (versions all start
    at 1). Three calls per security.
    Returns (rows, codes that could not be fetched)."""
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
    """Align the three tables and merge into one row per period. Only periods present in all three tables are kept. Pure
    function.

    First align by period end (date). For those that do not match, align by fiscal year and quarter (fiscalYear,
    period): FMP sometimes writes
    different period ends for the same period in the three tables (MSTR Q3 2026: the income statement says 10-25, the
    other two say 09-30; ACM: income statement 09-30, the other two 10-02),
    and aligning by date alone would drop the whole period. For such a period the period end is the date the majority of
    the three tables agree on, and if all three differ, the balance sheet's;
    if the three dates are more than MAX_SPREAD_DAYS apart they are not the same period."""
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
    # pick = {kind: [g[kind] for g in groups] for kind in frames}             # which row of each table each period is
    pick = {kind: [g[kind] for g in groups] for kind in frames}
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
    # gap = (accepted.dt.normalize() - out["period_end"]).dt.days                # latest receipt time of the three
    # tables
    gap = (accepted.dt.normalize() - out["period_end"]).dt.days
    imputed = accepted.isna() | (gap < PLACEHOLDER_DAYS)
    accepted = accepted.where(~imputed, out["period_end"] + pd.Timedelta(days=IMPUTE_DAYS[freq]))
    out["accepted_at"] = accepted
    out["known_imputed"] = imputed
    out["known_date"] = pd.to_datetime([known_session(ts.to_pydatetime()) for ts in accepted])
    out["sid"], out["freq"], out["version"] = sid, freq, 1
    return out[COLUMNS].drop_duplicates("period_end").reset_index(drop=True)


MAX_SPREAD_DAYS = 45


def _align(frames: dict[str, pd.DataFrame]) -> list[dict]:
    """Which rows of the three tables are the same period: [{"period_end", "income": date, "balance": date, "cashflow":
    date}]."""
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
    """The first close after the receipt time (US Eastern): if received before 16:00 it is that day (if a trading day),
    otherwise rolled to the next trading day.
    Uses the NYSE calendar, so days outside the data range can be computed too."""
    day = accepted_at.date()
    if accepted_at.time() >= time(16, 0):
        return cal.next_session(day)
    return day if cal.is_session(day) else cal.next_session(day)


def merge_versions(existing: pd.DataFrame, fresh: pd.DataFrame, day: date, tolerance: float = 1e-6) -> pd.DataFrame:
    """Merge newly fetched statements into the existing ones, returning the rows to append. Pure function.

    existing: the rows already in the statements table for these securities (all versions). fresh: the result of
    transform (versions all 1).
    - New period: version 1, known_date as computed by transform.
    - Existing period, where any line item differs from the stored latest version by more than tolerance (relative), or
      one side has a value and the other is null:
      append a row with version + 1, known_date = day (the day we noticed it changed), the rest as newly fetched.
    - Unchanged: not written."""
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
    """Which securities should have new statements: the latest period end is more than days days ago, or there is no
    statement at all."""
    latest = pd.to_datetime(statements[statements["freq"] == "Q"].groupby("sid")["period_end"].max())
    cut = pd.Timestamp(day) - timedelta(days=days)
    return [s for s in sids if s not in latest.index or latest[s] < cut]
