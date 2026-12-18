"""FMP's answers -> rows of QuantLab's tables. Pure functions: no requests here (provider.py makes them).

Everything that knows FMP's field names and quirks is in this file and in provider.py:
- The historical price fields are called adjOpen, adjHigh, adjLow, adjClose, but hold **unadjusted** raw prices.
- Splits are numerator / denominator, dividends the raw `dividend` field (adjDividend is adjusted for later splits).
- Statements come as three tables (income, balance, cash flow) that sometimes disagree on the period end; 10-20% of
  FMP's SEC receipt times (acceptedDate) are placeholders equal to the period end.
- Earnings have no "before the open or after the close" and no period end.
- Rating news carries a UTC publication time.
- FX is quoted USD*** (units per dollar); we store the reciprocal.
"""
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from quantlab.core import NY
from quantlab.data import calendar as cal
from quantlab.data.ingest.statements import known_session
from quantlab.data.schemas import STATEMENT_ITEMS, TABLES

PRICE_COLUMNS = list(TABLES["prices_daily"].columns)
STATEMENT_COLUMNS = list(TABLES["statements"].columns)
EARNING_COLUMNS = list(TABLES["earnings"].columns)
RATING_COLUMNS = list(TABLES["ratings"].columns)
ESTIMATE_COLUMNS = list(TABLES["estimates"].columns)
FX_COLUMNS = list(TABLES["fx_daily"].columns)
TREASURY_COLUMNS = list(TABLES["treasury_daily"].columns)
MATURITIES = TREASURY_COLUMNS[1:-1]


def concat(frames: list[pd.DataFrame], columns: list[str]) -> pd.DataFrame:
    """Concatenate, skipping empty frames (pandas changes column types when concatenating empty ones)."""
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=columns)


# -- Prices, splits, dividends --

# first trading day of the NYSE calendar; earlier corporate actions are not needed
CALENDAR_START = pd.Timestamp("1960-01-04")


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


# -- Statements --

# PLACEHOLDER_DAYS = 10                    # receipt time less than 10 days after the period end = placeholder
PLACEHOLDER_DAYS = 10
IMPUTE_DAYS = {"Q": 45, "A": 90}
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




def statement_rows(sid: int, freq: str, income: list, balance: list, cashflow: list) -> pd.DataFrame:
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
            return pd.DataFrame(columns=STATEMENT_COLUMNS)
        f = pd.DataFrame(rows)
        f = f[f["date"].notna()].drop_duplicates("date").set_index("date")
        frames[kind] = f
    groups = _align(frames)
    if not groups:
        return pd.DataFrame(columns=STATEMENT_COLUMNS)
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
    return out[STATEMENT_COLUMNS].drop_duplicates("period_end").reset_index(drop=True)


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


# -- Earnings --

def calendar_rows(got: list[dict], symbols: dict[str, int]) -> pd.DataFrame:
    """Earnings calendar -> rows of the earnings table, keeping only tracked securities. Pure function."""
    by_symbol: dict[str, list[dict]] = {}
    for x in got:
        if x.get("symbol") in symbols:
            by_symbol.setdefault(x["symbol"], []).append(x)
    return concat([earning_rows(symbols[s], rows) for s, rows in by_symbol.items()], EARNING_COLUMNS)


def earning_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """One security's announcements -> rows of the earnings table. Pure function. Those with null actual EPS (not
    announced yet) are dropped; if several rows share a day keep the last."""
    d = pd.DataFrame(rows)
    if d.empty or "date" not in d:
        return pd.DataFrame(columns=EARNING_COLUMNS)
    num = lambda c: pd.to_numeric(d[c], errors="coerce") if c in d else pd.Series(float("nan"), index=d.index)   # noqa: E731
    out = pd.DataFrame({"sid": sid, "announce_date": pd.to_datetime(d["date"], errors="coerce"), "period_end": pd.NaT,
                        "when": None, "eps_actual": num("epsActual"), "eps_estimate": num("epsEstimated"),
                        "revenue_actual": num("revenueActual"), "revenue_estimate": num("revenueEstimated")})
    out = out[out["announce_date"].notna() & out["eps_actual"].notna()]
    out = out.drop_duplicates("announce_date", keep="last").sort_values("announce_date")
    out["known_date"] = [known_after(d.date()) for d in out["announce_date"]]
    out["known_date"] = pd.to_datetime(out["known_date"])
    return out[EARNING_COLUMNS].reset_index(drop=True)


def known_after(announce: date) -> date:
    """The 2nd trading day after the announcement date."""
    return cal.next_session(cal.next_session(announce))


# -- Analyst ratings --

def rating_rows(sid: int, rows: list[dict]) -> pd.DataFrame:
    """One security's rating records -> rows of the ratings table. Pure function.
    date prefers publishedDate (converted to Eastern; if published after 16:00 the known date rolls forward), otherwise
    date. Rows with no firm name are dropped."""
    out = []
    for x in rows:
        firm = (x.get("gradingCompany") or "").strip()
        if not firm:
            continue
        published = _published(x.get("publishedDate"))
        if published is not None:
            day = published.date()
            known = cal.next_session(day) if published.time() >= time(16, 0) or not cal.is_session(day) else day
        else:
            try:
                day = date.fromisoformat(str(x.get("date"))[:10])
            except ValueError:
                continue
            known = day if cal.is_session(day) else cal.next_session(day)
        out.append({"sid": sid, "date": day, "firm": firm, "action": x.get("action") or "",
                    "from_grade": x.get("previousGrade") or None, "to_grade": x.get("newGrade") or None,
                    "known_date": known})
    if not out:
        return pd.DataFrame(columns=RATING_COLUMNS)
    d = pd.DataFrame(out, columns=RATING_COLUMNS)
    d["date"], d["known_date"] = pd.to_datetime(d["date"]), pd.to_datetime(d["known_date"])
    return d.drop_duplicates(["sid", "date", "firm"], keep="first").sort_values("date").reset_index(drop=True)


def _published(text) -> datetime | None:
    if not text:
        return None
    try:
        return pd.Timestamp(text).tz_convert(NY).to_pydatetime() if pd.Timestamp(text).tzinfo else \
            pd.Timestamp(text).tz_localize("UTC").tz_convert(NY).to_pydatetime()
    except (ValueError, TypeError):
        return None


def _news_day(text) -> date | None:
    t = _published(text)
    return t.date() if t is not None else None


# -- Estimates --

KEEP_PAST_DAYS = 120


def estimate_rows(sid: int, freq: str, rows: list[dict], day: date) -> pd.DataFrame:
    """One security's estimates of one frequency -> rows of the estimates table (date and known_date are both day). Pure
    function."""
    d = pd.DataFrame(rows)
    if d.empty or "date" not in d:
        return pd.DataFrame(columns=ESTIMATE_COLUMNS)
    num = lambda c: pd.to_numeric(d[c], errors="coerce") if c in d else pd.Series(float("nan"), index=d.index)   # noqa: E731
    out = pd.DataFrame({"sid": sid, "date": pd.Timestamp(day), "freq": freq,
                        "period_end": pd.to_datetime(d["date"], errors="coerce"),
                        "eps_avg": num("epsAvg"), "eps_high": num("epsHigh"), "eps_low": num("epsLow"),
                        "revenue_avg": num("revenueAvg"),
                        "n_analysts": num("numAnalystsEps").round().astype("Int32"), "known_date": pd.Timestamp(day)})
    keep = out["period_end"].notna() & (out["period_end"] >= pd.Timestamp(day - timedelta(days=KEEP_PAST_DAYS)))
    keep &= out[["eps_avg", "revenue_avg"]].notna().any(axis=1)
    return out[keep].drop_duplicates("period_end").sort_values("period_end")[ESTIMATE_COLUMNS].reset_index(drop=True)


# -- FX --

def fx_rows(currency: str, rows: list[dict]) -> pd.DataFrame:
    """One currency's USD*** daily bars -> rows of fx_daily (usd_per_unit = 1 / price). Pure function.
    Rows on non-trading days or with a non-positive price are dropped."""
    d = pd.DataFrame(rows)
    if d.empty or "date" not in d:
        return pd.DataFrame(columns=FX_COLUMNS)
    price = pd.to_numeric(d.get("price", d.get("close")), errors="coerce")
    out = pd.DataFrame({"currency": currency, "date": pd.to_datetime(d["date"], errors="coerce"), "usd_per_unit": 1 / price})
    ok = out["date"].notna() & (price > 0)
    out = out[ok]
    out = out[[x.year >= 1960 and cal.is_session(x.date()) for x in out["date"]]]
    out = out.drop_duplicates("date").sort_values("date")
    return out.assign(known_date=out["date"])[FX_COLUMNS].reset_index(drop=True)


# -- Treasury yields --

def treasury_rows(rows: list[dict]) -> pd.DataFrame:
    """treasury-rates rows (percent a year) -> rows of treasury_daily (fractions a year). Pure function.
    Rows on days the NYSE is closed, with no date, or with every maturity missing are dropped; a maturity FMP left out is
    empty."""
    d = pd.DataFrame(rows)
    if d.empty or "date" not in d:
        return pd.DataFrame(columns=TREASURY_COLUMNS)
    out = pd.DataFrame({"date": pd.to_datetime(d["date"], errors="coerce")})
    for m in MATURITIES:
        out[m] = pd.to_numeric(d[m], errors="coerce") / 100 if m in d else float("nan")
    out = out[out["date"].notna() & out[MATURITIES].notna().any(axis=1)]
    out = out[[x.year >= 1960 and cal.is_session(x.date()) for x in out["date"]]]
    out = out.drop_duplicates("date").sort_values("date")
    return out.assign(known_date=out["date"])[TREASURY_COLUMNS].reset_index(drop=True)
