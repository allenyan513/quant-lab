"""Fundamentals as known at each month end, and the factors built on them.

A clean port of P6 (research/p06-data/fundamentals.py, panel.factors) and
P7 (price_factors: volatility, max day) - qf never imports research code.

    statements_from_fmp(...)   FMP's three statements -> one row per (sid, kind, period end)
    ttm(statements)            quarterly rows -> trailing twelve months (flow items summed)
    point_in_time(st, months)  each (sid, month end): the newest numbers known then
    factors(monthly, prices)   P8's 18 factors from those numbers and prices

The rules, each P6's:
  * a period's three statements are joined on its end date; it is known
    when the LAST of them was accepted by the SEC
  * placeholder acceptance times (within 10 days of the period end) are
    replaced by the SEC's latest deadline: +45 days a quarter, +90 a year
  * TTM only from four CONSECUTIVE quarters (newest and oldest ends 270 +- 25
    days apart); the annual report fills in otherwise; newest PERIOD wins,
    a late amendment to an old year never replaces a newer quarter
  * numbers older than 15 months are no data
Three differences, on purpose (P6's results were 99% the same, the rest
is these): duplicate periods a few days apart are merged (dedupe_periods),
sorts are stable so ties never depend on row order, and an annual value
fills a blank TTM item only if that report is fresh. And: P6 counted a filing from the first calendar
month end after its acceptance; qf counts it from the first session CLOSE
after it (statements.known), so a 10-Q accepted at 17:00 on the month's
last trading day waits a month in qf. That is the decision qf models: made
at that close.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qf.calendar import Calendar

STATEMENTS = ["income-statement", "balance-sheet-statement", "cash-flow-statement"]
FLOW = {"income-statement": ["revenue", "grossProfit", "operatingIncome", "ebit", "ebitda", "interestExpense",
                             "incomeBeforeTax", "netIncome", "researchAndDevelopmentExpenses",
                             "sellingGeneralAndAdministrativeExpenses"],
        "cash-flow-statement": ["operatingCashFlow", "capitalExpenditure", "freeCashFlow", "commonDividendsPaid",
                                "commonStockRepurchased", "commonStockIssuance", "stockBasedCompensation",
                                "depreciationAndAmortization", "acquisitionsNet"]}
STOCK = {"income-statement": ["weightedAverageShsOut"],
         "balance-sheet-statement": ["totalAssets", "totalCurrentAssets", "totalCurrentLiabilities",
                                     "cashAndShortTermInvestments", "inventory", "netReceivables",
                                     "propertyPlantEquipmentNet", "goodwillAndIntangibleAssets", "totalLiabilities",
                                     "totalDebt", "totalStockholdersEquity", "retainedEarnings", "preferredStock",
                                     "minorityInterest"]}
FLOW_FIELDS = [f for fs in FLOW.values() for f in fs]
STOCK_FIELDS = [f for fs in STOCK.values() for f in fs]
FIELDS = FLOW_FIELDS + STOCK_FIELDS
PLACEHOLDER_DAYS = 10
DEADLINE_DAYS = {"quarter": 45, "annual": 90}
STALE_MONTHS = 15
CLOSE = pd.Timedelta(hours=16)
FACTORS = ["return_on_capital", "earnings_yield", "fcf_margin", "altman_z", "share_issuance", "dividend_yield",
           "profitable", "roa", "gross_profitability", "book_to_market", "sales_to_price", "asset_growth",
           "leverage", "size", "momentum_12_1", "reversal_1m", "volatility_12m", "max_day_1m"]
VOL_WINDOW, VOL_MIN_DAYS = 252, 120          # P7


# ---------------------------------------------------------------------------
# statements
# ---------------------------------------------------------------------------
def known_session(cal: Calendar, stamps: pd.Series) -> pd.Series:
    """The first session whose 16:00 close is at or after the timestamp."""
    t = pd.to_datetime(stamps)
    day = t.dt.normalize()
    late = ((t - day) > CLOSE).to_numpy().astype(int)
    v = cal.sessions().to_numpy()
    i = np.searchsorted(v, day.to_numpy(), "left") + late
    out = np.full(len(i), np.datetime64("NaT"), dtype="datetime64[ns]")
    ok = i < len(v)
    out[ok] = v[np.minimum(i, len(v) - 1)][ok]
    return pd.Series(out, index=stamps.index)


def statements_from_fmp(sid: str, ticker: str, kind: str, answers: dict[str, list]) -> pd.DataFrame:
    """One company's answers for one period type -> one row per period end.
    answers: {statement endpoint: FMP rows}."""
    parts = []
    for st in STATEMENTS:
        rows = answers.get(st) or []
        fields = FLOW.get(st, []) + STOCK.get(st, [])
        if not rows:
            continue
        d = pd.DataFrame(rows)
        keep = ["date", "acceptedDate"] + [f for f in fields if f in d.columns]
        d = d[keep].drop_duplicates("date").rename(columns={"acceptedDate": f"accepted_{st}"})
        parts.append(d.set_index("date"))
    if not parts:
        return pd.DataFrame()
    p = pd.concat(parts, axis=1)
    acc = p[[c for c in p.columns if c.startswith("accepted_")]]
    p["known_at"] = pd.to_datetime(acc.stack(), errors="coerce").groupby(level=0).max()
    p = p.drop(columns=acc.columns).reset_index().rename(columns={"date": "period_end"})
    p["period_end"] = pd.to_datetime(p["period_end"])
    p["kind"], p["sid"], p["ticker"] = kind, sid, ticker
    return p


def clean_statements(s: pd.DataFrame, cal: Calendar) -> pd.DataFrame:
    """P6's cleaning, then the session each period becomes known."""
    s = s.copy()
    for f in FIELDS:
        if f not in s.columns:
            s[f] = np.nan
        s[f] = pd.to_numeric(s[f], errors="coerce").astype(float)
    s.loc[s["revenue"] < 0, "revenue"] = np.nan           # FMP's derived Q4 can go negative
    placeholder = (s["known_at"] - s["period_end"]).dt.days < PLACEHOLDER_DAYS
    s["known_imputed"] = placeholder
    s.loc[placeholder, "known_at"] = s.loc[placeholder, "period_end"] + pd.to_timedelta(
        s.loc[placeholder, "kind"].map(DEADLINE_DAYS), unit="D")
    s = s[s["known_at"].notna()]
    s = s.sort_values("known_at").drop_duplicates(["sid", "kind", "period_end"])
    s["known"] = known_session(cal, s["known_at"])
    return s[s["known"].notna()].reset_index(drop=True)


# ---------------------------------------------------------------------------
# TTM and point in time
# ---------------------------------------------------------------------------
NEAR_DUPLICATE_DAYS = 7


def dedupe_periods(st: pd.DataFrame) -> pd.DataFrame:
    """FMP sometimes has the same fiscal period twice, a few days apart
    (ANF's year to 2020-01-31 and to 2020-02-01, one of them mostly empty).
    P6 kept both, and which one won a tie depended on sort order. qf merges
    them into one: each field from the most complete record, else from the
    other; known when the LATER of them was (the safe side); the later end
    date. That also repairs TTMs whose four-in-a-row test the duplicate broke."""
    st = st.sort_values(["sid", "kind", "period_end"], kind="stable").copy()
    gap = st.groupby(["sid", "kind"])["period_end"].diff().dt.days
    st["_cluster"] = (gap.isna() | (gap > NEAR_DUPLICATE_DAYS)).cumsum()
    dup = st["_cluster"].duplicated(keep=False)
    if not dup.any():
        return st.drop(columns="_cluster")
    single, multi = st[~dup], st[dup].copy()
    multi["_filled"] = multi[FIELDS].notna().sum(axis=1)
    multi = multi.sort_values(["_cluster", "_filled", "period_end"], ascending=[True, False, False], kind="stable")
    g = multi.groupby("_cluster", sort=False)
    merged = g[FIELDS].first()                               # first non-null, most complete record first
    keep = g.agg(sid=("sid", "first"), kind=("kind", "first"), period_end=("period_end", "max"),
                 known=("known", "max"), known_at=("known_at", "max"))
    other = [c for c in multi.columns if c not in FIELDS and c not in keep.columns and not c.startswith("_")]
    rest = g[other].first() if other else None
    out = pd.concat([keep, merged] + ([rest] if rest is not None else []), axis=1).reset_index(drop=True)
    return pd.concat([single.drop(columns="_cluster"), out], ignore_index=True)


def ttm(st: pd.DataFrame) -> pd.DataFrame:
    q = st[st["kind"] == "quarter"].sort_values(["sid", "period_end"], kind="stable").copy()
    g = q.groupby("sid")
    span = (q["period_end"] - g["period_end"].shift(3)).dt.days
    four = span.between(270 - 25, 270 + 25)
    for f in FLOW_FIELDS:
        q[f] = g[f].rolling(4, min_periods=4).sum().reset_index(level=0, drop=True).where(four)
    q["known"] = g["known"].cummax()                       # known once all four are
    return q


def _as_of(records: pd.DataFrame, months: pd.DataFrame, label: str) -> pd.DataFrame:
    # Stable, full-key sorts: the same input always gives the same answer.
    r = records.sort_values(["sid", "known", "period_end"], kind="stable").copy()
    r = r[r["period_end"] >= r.groupby("sid")["period_end"].cummax()]
    r = r.sort_values(["known", "sid", "period_end"], kind="stable")
    m = months.sort_values("month_end").copy()
    r["known"] = r["known"].astype("datetime64[ns]")
    m["month_end"] = m["month_end"].astype("datetime64[ns]")
    out = pd.merge_asof(m, r, left_on="month_end", right_on="known", by="sid", direction="backward",
                        allow_exact_matches=True)            # known <= as_of
    return out.rename(columns={"period_end": f"period_{label}", "known": f"known_{label}",
                               "known_at": f"known_at_{label}"})


def point_in_time(st: pd.DataFrame, months: pd.DataFrame) -> pd.DataFrame:
    """months: sid, month, month_end (sessions). One row per input row."""
    st = dedupe_periods(st)
    cols = ["sid", "period_end", "known", "known_at", *FIELDS]
    quarterly = _as_of(ttm(st)[cols], months, "q")
    annual = _as_of(st.loc[st["kind"] == "annual", cols], months[["sid", "month", "month_end"]], "a")
    both = quarterly.merge(annual, on=["sid", "month", "month_end"], suffixes=("", "_a"))
    q_newer = both["period_q"] >= both["period_a"].fillna(pd.Timestamp.min)
    # An annual value fills a blank TTM item only if that annual report is
    # itself fresh (P6 could fill 2021 from a 2007 report).
    annual_age = (pd.to_datetime(both["month_end"]) - pd.to_datetime(both["period_a"])).dt.days / 30.44
    annual_ok = annual_age <= STALE_MONTHS
    out = both[["sid", "month", "month_end"]].copy()
    for f in FIELDS:
        out[f] = np.where(q_newer & both[f].notna(), both[f], both[f"{f}_a"].where(annual_ok))
    out["period_end"] = both["period_q"].where(q_newer, both["period_a"])
    out["known_at"] = both["known_at_q"].where(q_newer, both["known_at_a"])
    out["source"] = np.where(q_newer & both["netIncome"].notna(), "TTM",
                             np.where(both["period_a"].notna(), "annual", "none"))
    age = (pd.to_datetime(out["month_end"]) - pd.to_datetime(out["period_end"])).dt.days / 30.44
    stale = age > STALE_MONTHS
    out.loc[stale, FIELDS] = np.nan
    out.loc[stale | out["period_end"].isna(), "source"] = "none"
    out["age_months"] = age.where(~stale)
    return out


# ---------------------------------------------------------------------------
# factors
# ---------------------------------------------------------------------------
def _ratio(a: pd.Series, b: pd.Series) -> pd.Series:
    return a / b.where(b > 0)


def _back(m: pd.DataFrame, cols: list[str], n: int) -> pd.DataFrame:
    past = m[["sid", "month", *cols]].copy()
    past["month"] = past["month"] + n
    return m[["sid", "month"]].merge(past, on=["sid", "month"], how="left")[cols].set_axis(m.index)


def daily_price_factors(prices: pd.DataFrame, months: pd.DataFrame) -> pd.DataFrame:
    """P7: 12-month volatility (252 sessions, >= 120 of them, annualised) at
    the month end, and the month's biggest daily return."""
    p = prices.sort_values(["sid", "date"])
    vol = (p.groupby("sid")["ret"].rolling(VOL_WINDOW, min_periods=VOL_MIN_DAYS).std()
           .reset_index(level=0, drop=True) * np.sqrt(252))
    p = p.assign(vol=vol, month=p["date"].dt.to_period("M"))
    g = p.groupby(["sid", "month"])
    out = pd.DataFrame({"volatility_12m": g["vol"].last(), "max_day_1m": g["ret"].max()})
    return months[["sid", "month"]].merge(out.reset_index(), on=["sid", "month"], how="left")[
        ["volatility_12m", "max_day_1m"]].set_axis(months.index)


def factors(m: pd.DataFrame, prices: pd.DataFrame | None = None) -> pd.DataFrame:
    """P6's factors (panel.factors) + P7's two daily ones. `m` is a monthly
    table with the fundamentals, mcap, ret - and the 12 months before the
    months wanted (for share issuance, asset growth, momentum)."""
    f = pd.DataFrame(index=m.index)
    assets = m["totalAssets"].where(m["totalAssets"] > 0)
    equity = m["totalStockholdersEquity"].where(m["totalStockholdersEquity"] > 0)
    f["return_on_capital"] = _ratio(m["operatingIncome"], m["totalAssets"] - m["totalCurrentLiabilities"])
    f["earnings_yield"] = _ratio(m["netIncome"], m["mcap"])
    f["fcf_margin"] = _ratio(m["freeCashFlow"], m["revenue"])
    f["altman_z"] = (1.2 * (m["totalCurrentAssets"] - m["totalCurrentLiabilities"]) / assets
                     + 1.4 * m["retainedEarnings"] / assets + 3.3 * m["ebit"] / assets
                     + 0.6 * _ratio(m["mcap"], m["totalLiabilities"]) + 1.0 * m["revenue"] / assets)
    f["share_issuance"] = _ratio(m["weightedAverageShsOut"], _back(m, ["weightedAverageShsOut"], 12)
                                 ["weightedAverageShsOut"]) - 1
    f["dividend_yield"] = _ratio(-m["commonDividendsPaid"], m["mcap"])
    f["profitable"] = (m["netIncome"] > 0).astype(float).where(m["netIncome"].notna())
    f["roa"] = m["netIncome"] / assets
    f["gross_profitability"] = m["grossProfit"] / assets
    f["book_to_market"] = equity / m["mcap"].where(m["mcap"] > 0)
    f["sales_to_price"] = _ratio(m["revenue"], m["mcap"])
    f["asset_growth"] = _ratio(m["totalAssets"], _back(m, ["totalAssets"], 12)["totalAssets"]) - 1
    f["leverage"] = _ratio(m["totalAssets"], m["totalStockholdersEquity"])
    f["size"] = np.log(m["mcap"].where(m["mcap"] > 0))
    # 12-1 momentum by compounding the monthly returns t-11 .. t-1 (each made
    # inside one price series), not by dividing two price levels.
    rets = pd.concat([_back(m, ["ret"], k)["ret"].rename(k) for k in range(1, 12)], axis=1)
    f["momentum_12_1"] = np.expm1(np.log1p(rets).sum(axis=1, min_count=11))
    f["reversal_1m"] = m["ret"]
    if prices is not None:
        f[["volatility_12m", "max_day_1m"]] = daily_price_factors(prices, m)
    return f.replace([np.inf, -np.inf], np.nan)
