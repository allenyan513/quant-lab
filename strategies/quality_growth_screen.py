"""P15: a retail "excellent companies" screen, as a Finviz user would run it -
eleven pass/fail filters, hold whatever passes, equal weight, monthly.

The screen (from a Chinese YouTube explainer on quantitative stock picking,
fixed before any backtest; research/p15-quality-growth-screen/):

    scope        S&P 500, USA, market cap > $10B    -> qf: eligible and $10B+
    profitable   gross margin > 10%, operating margin > 10%      (TTM)
    growing      EPS growth past 3Y and 5Y > 10% a year, sales growth past 5Y > 10% a year
    solid        total debt / equity < 1
    in favour    price up over the past year, price above its 200-day average

What qf cannot match: there is no point-in-time S&P 500 membership, so $10B+
stands in for it; "USA" is the universe already (SEC filers on NYSE / NASDAQ,
no ADRs). Finviz's exact formulas are not published; the readings here:

  * margins: TTM gross profit and operating income over TTM revenue (the
    month-end panel, P6's point-in-time rules)
  * growth: compound annual growth from the newest fiscal year known to the
    one 3 (5) years before it - the annual report, or four quarters summed
    when FMP lacks that annual (GOOGL has no 2018 / 2020 annuals); EPS =
    net income / weighted shares (FMP restates shares for splits, so the
    ratio is clean); growth from a loss or to a loss is undefined = fail
  * debt / equity: total debt (short-term borrowings included) over equity;
    negative equity fails (Finviz would print a negative ratio, which is
    "< 1", but a company owing more than it owns is not "solid")
  * one year = 252 sessions of dividend-adjusted closes; the 200-day average
    is of the same closes

A missing number fails its condition: a screen only lists what it can show.
update() is the number of conditions met (0-8), so study() can look at it;
create_targets() holds the companies that meet all of them. No company passing ->
all cash.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qf.strategy import Schedule, Strategy
from qf.strategy import construct as C

CONDITIONS = ["gross_margin", "operating_margin", "eps_growth_3y", "eps_growth_5y", "sales_growth_5y",
              "debt_equity", "return_1y", "above_sma"]
GROWTH = {"eps_growth_3y": ("eps", 3), "eps_growth_5y": ("eps", 5), "sales_growth_5y": ("revenue", 5)}


class QualityGrowthScreen(Strategy):
    name = "quality_growth_screen"
    schedule = Schedule.month_end()
    params = {"min_mcap": 10e9, "min_gross_margin": 0.10, "min_operating_margin": 0.10,
              "min_eps_growth_3y": 0.10, "min_eps_growth_5y": 0.10, "min_sales_growth_5y": 0.10,
              "max_debt_equity": 1.0, "min_return_1y": 0.0, "sma_days": 200, "return_days": 252,
              "max_annual_age_days": 456,           # 15 months: fundamentals.STALE_MONTHS
              "year_match_days": 45}                # a fiscal year "3 years before" may end +-45 days off

    def select(self, ctx):
        return ctx.universe(min_mcap=self.params["min_mcap"])

    def update(self, ctx, sids):
        return self.conditions(ctx, sids).sum(axis=1).astype(float)

    def create_targets(self, ctx, scores):
        return C.equal_weight(scores.index[(scores == len(CONDITIONS)).to_numpy()])

    # -- the eight tests ------------------------------------------------------
    def conditions(self, ctx, sids) -> pd.DataFrame:
        """One row per company, one boolean column per condition (NaN = False)."""
        p = self.params
        sids = pd.Index(sids)
        m = ctx.monthly(["revenue", "grossProfit", "operatingIncome", "totalDebt", "totalStockholdersEquity"], sids)
        revenue = m["revenue"].where(m["revenue"] > 0)
        equity = m["totalStockholdersEquity"].where(m["totalStockholdersEquity"] > 0)
        growth = self.growth(ctx, sids)
        px = ctx.prices(sids, lookback=p["return_days"] + 1)
        ret_1y = px.iloc[-1] / px.iloc[0] - 1 if len(px) == p["return_days"] + 1 else pd.Series(np.nan, index=sids)
        sma = px.iloc[-p["sma_days"]:].mean()
        out = pd.DataFrame({
            "gross_margin": m["grossProfit"] / revenue > p["min_gross_margin"],
            "operating_margin": m["operatingIncome"] / revenue > p["min_operating_margin"],
            "eps_growth_3y": growth["eps_growth_3y"] > p["min_eps_growth_3y"],
            "eps_growth_5y": growth["eps_growth_5y"] > p["min_eps_growth_5y"],
            "sales_growth_5y": growth["sales_growth_5y"] > p["min_sales_growth_5y"],
            "debt_equity": m["totalDebt"] / equity < p["max_debt_equity"],
            "return_1y": ret_1y > p["min_return_1y"],
            "above_sma": px.iloc[-1] > sma,
        }, index=sids)
        return out[CONDITIONS].fillna(False).astype(bool)

    def growth(self, ctx, sids) -> pd.DataFrame:
        """Compound annual growth of EPS and revenue over 3 and 5 fiscal years,
        from the newest fiscal year known at as_of (NaN when either end is
        missing, not positive, or the newest year is stale)."""
        p = self.params
        years = fiscal_years(ctx.history("statements", sids, ["kind", "period_end", "revenue", "netIncome",
                                                               "weightedAverageShsOut"]))
        annual = years[years["annual"]]
        now = annual.loc[annual.groupby("sid")["period_end"].idxmax()].set_index("sid") if len(annual) else annual
        now = now[(ctx.as_of - now["period_end"]).dt.days <= p["max_annual_age_days"]]
        out = pd.DataFrame(index=pd.Index(sids))
        for col, (field, n) in GROWTH.items():
            then = value_near(years, now["period_end"] - pd.DateOffset(years=n), field, p["year_match_days"])
            out[col] = cagr(now[field], then, n).reindex(out.index)
        return out


def fiscal_years(st: pd.DataFrame) -> pd.DataFrame:
    """Annual reports plus four-quarter sums (consecutive: newest and oldest
    ends 270 +- 25 days apart, fundamentals.ttm's rule), each with EPS.
    `annual` marks the reports; a quarter sum is only a stand-in for a
    missing year."""
    cols = ["sid", "period_end", "revenue", "netIncome", "weightedAverageShsOut"]
    a = st.loc[st["kind"] == "annual", cols].assign(annual=True)
    q = st.loc[st["kind"] == "quarter", cols].sort_values(["sid", "period_end"], kind="stable")
    g = q.groupby("sid")
    four = (q["period_end"] - g["period_end"].shift(3)).dt.days.between(270 - 25, 270 + 25)
    for f, how in (("revenue", "sum"), ("netIncome", "sum"), ("weightedAverageShsOut", "mean")):
        q[f] = getattr(g[f].rolling(4, min_periods=4), how)().reset_index(level=0, drop=True).where(four)
    years = pd.concat([a, q[four].assign(annual=False)], ignore_index=True)
    return years.assign(eps=years["netIncome"] / years["weightedAverageShsOut"])


def value_near(years: pd.DataFrame, when: pd.Series, field: str, days: int) -> pd.Series:
    """Each sid's `field` for the fiscal year ending closest to when[sid]
    (within `days`); an annual report beats a quarter sum."""
    if not len(when):
        return pd.Series(dtype=float)
    y = years[years["sid"].isin(when.index)].copy()
    y["gap"] = (y["period_end"] - y["sid"].map(when)).dt.days.abs()
    y = y[(y["gap"] <= days) & y[field].notna()]
    y = y.sort_values(["sid", "annual", "gap"], ascending=[True, False, True], kind="stable")
    return y.drop_duplicates("sid").set_index("sid")[field]


def cagr(now: pd.Series, then: pd.Series, years: int) -> pd.Series:
    """(now / then)^(1/years) - 1, only when both are positive."""
    then = then.reindex(now.index)
    ok = (now > 0) & (then > 0)
    return ((now / then) ** (1 / years) - 1).where(ok)
