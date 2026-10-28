"""P15's eleven-filter screen (strategies/quality_growth_screen.py): each
condition on its line and either side of it, the growth arithmetic, the
fiscal-year matching and its quarter-sum stand-in.

A toy market of one company, built fresh per case: `world(**changes)`
starts from a company that passes everything and changes one thing. The
real-store cases at the end pin the screen on known names.
"""

import numpy as np
import pandas as pd
import pytest

from qf import Context, Data, DataStore
from strategies.quality_growth_screen import CONDITIONS, QualityGrowthScreen, cagr

AS_OF = pd.Timestamp("2024-12-31")
DAYS = pd.bdate_range("2023-11-01", AS_OF)               # > 253 sessions: one year of returns fits
BASE = {"mcap": 50e9, "revenue": 1000.0, "grossProfit": 400.0, "operatingIncome": 200.0,
        "totalDebt": 50.0, "totalStockholdersEquity": 100.0}
# EPS (shares = 1) 4.0 now, 2.0 three years before, 1.0 five; revenue 1000 / 500.
ANNUALS = {"2023-12-31": (4.0, 1000.0), "2020-12-31": (2.0, 700.0), "2018-12-31": (1.0, 500.0)}


def world(tmp_path, *, monthly=None, annuals=None, quarters=(), prices=None, known_lag_days=45) -> Data:
    """One company "A". annuals: {period_end: (net income, revenue)}; quarters:
    [(period_end, net income, revenue)]; prices: closes, one per DAYS."""
    close = np.linspace(100, 150, len(DAYS)) if prices is None else np.asarray(prices, dtype=float)
    px = pd.DataFrame({"sid": "A", "date": DAYS, "ticker": "A", "adj_close": close,
                       "ret": pd.Series(close).pct_change().to_numpy()})
    month = pd.DataFrame([{"sid": "A", "month": pd.Period("2024-12", "M"), "month_end": AS_OF,
                           "eligible": True, "sector": "Tech", **BASE, **(monthly or {})}])
    rows = [("annual", pe, ni, rev) for pe, (ni, rev) in (ANNUALS if annuals is None else annuals).items()]
    rows += [("quarter", pe, ni, rev) for pe, ni, rev in quarters]
    st = pd.DataFrame(rows, columns=["kind", "period_end", "netIncome", "revenue"])
    st["period_end"] = pd.to_datetime(st["period_end"])
    st = st.assign(sid="A", weightedAverageShsOut=1.0, known=st["period_end"] + pd.Timedelta(days=known_lag_days))
    return Data(DataStore(tmp_path), tables={"calendar": pd.DataFrame({"date": DAYS}), "prices_daily": px,
                                             "monthly": month, "statements": st})


def passed(data: Data, **params) -> pd.Series:
    """Company A's eight conditions at AS_OF."""
    return QualityGrowthScreen(**params).conditions(Context(data, AS_OF), pd.Index(["A"])).loc["A"]


def failed(data: Data, **params) -> list[str]:
    row = passed(data, **params)
    return [c for c in CONDITIONS if not row[c]]


# -- the base company and the portfolio ----------------------------------------
def test_the_base_company_passes_everything_and_is_held_alone(tmp_path):
    data = world(tmp_path)
    assert failed(data) == []
    w = QualityGrowthScreen().decide(Context(data, AS_OF))
    assert w.to_dict() == {"A": 1.0}


def test_failing_one_condition_drops_it_and_the_portfolio_is_cash(tmp_path):
    data = world(tmp_path, monthly={"operatingIncome": 50.0})          # 5% operating margin
    assert failed(data) == ["operating_margin"]
    s = QualityGrowthScreen()
    ctx = Context(data, AS_OF)
    assert s.scores(ctx, s.universe(ctx)).loc["A"] == 7.0
    assert s.decide(ctx).empty                                          # nothing passes: all cash


def test_below_ten_billion_is_not_even_considered(tmp_path):
    ctx = Context(world(tmp_path, monthly={"mcap": 10e9 - 1}), AS_OF)
    assert list(QualityGrowthScreen().universe(ctx)) == []
    assert list(QualityGrowthScreen().universe(Context(world(tmp_path, monthly={"mcap": 10e9}), AS_OF))) == ["A"]


# -- margins and debt: on the line and either side -------------------------------
@pytest.mark.parametrize("field, condition", [("grossProfit", "gross_margin"),
                                              ("operatingIncome", "operating_margin")])
@pytest.mark.parametrize("value, ok", [(99.9, False), (100.0, False), (100.1, True)])   # / revenue 1000
def test_margins_must_be_above_ten_percent(tmp_path, field, condition, value, ok):
    assert bool(passed(world(tmp_path, monthly={field: value}))[condition]) is ok


def test_margins_without_revenue_fail(tmp_path):
    row = passed(world(tmp_path, monthly={"revenue": 0.0}))
    assert not row["gross_margin"] and not row["operating_margin"]


@pytest.mark.parametrize("debt, ok", [(99.0, True), (100.0, False), (101.0, False)])   # / equity 100
def test_debt_must_be_below_equity(tmp_path, debt, ok):
    assert bool(passed(world(tmp_path, monthly={"totalDebt": debt}))["debt_equity"]) is ok


def test_negative_equity_fails_even_though_the_ratio_is_below_one(tmp_path):
    assert failed(world(tmp_path, monthly={"totalStockholdersEquity": -100.0})) == ["debt_equity"]


def test_missing_debt_fails(tmp_path):
    assert failed(world(tmp_path, monthly={"totalDebt": np.nan})) == ["debt_equity"]


# -- growth ---------------------------------------------------------------------
def test_cagr_by_hand():
    now = pd.Series({"A": 4.0, "B": 4.0, "C": -1.0, "D": 4.0})
    then = pd.Series({"A": 2.0, "B": -2.0, "C": 1.0, "D": 0.0})
    g = cagr(now, then, 3)
    assert g["A"] == pytest.approx(2 ** (1 / 3) - 1)                    # 0.2599
    assert g[["B", "C", "D"]].isna().all()                              # from a loss, to a loss, from zero (not +inf)


def test_growth_of_the_base_company(tmp_path):
    s = QualityGrowthScreen()
    g = s.growth(Context(world(tmp_path), AS_OF), pd.Index(["A"])).loc["A"]
    assert g["eps_growth_3y"] == pytest.approx(2 ** (1 / 3) - 1)      # 4.0 / 2.0 over 3 years
    assert g["eps_growth_5y"] == pytest.approx(4 ** (1 / 5) - 1)      # 4.0 / 1.0 over 5: 0.3195
    assert g["sales_growth_5y"] == pytest.approx(2 ** (1 / 5) - 1)    # 1000 / 500 over 5: 0.1487


@pytest.mark.parametrize("nudge, ok", [(1 - 1e-6, True), (1 + 1e-6, False)])
def test_eps_growth_must_be_above_ten_percent(tmp_path, nudge, ok):
    then = 4.0 / 1.1 ** 3 * nudge                                       # 10% a year, a hair either side
    data = world(tmp_path, annuals={**ANNUALS, "2020-12-31": (then, 700.0)})
    assert bool(passed(data)["eps_growth_3y"]) is ok


def test_a_loss_five_years_ago_fails_eps_growth(tmp_path):
    data = world(tmp_path, annuals={**ANNUALS, "2018-12-31": (-1.0, 500.0)})
    assert failed(data) == ["eps_growth_5y"]


def test_a_missing_year_is_filled_from_four_quarters(tmp_path):
    annuals = {k: v for k, v in ANNUALS.items() if k != "2018-12-31"}
    quarters = [(pe, 0.25, 125.0) for pe in ("2018-03-31", "2018-06-30", "2018-09-30", "2018-12-31")]
    assert failed(world(tmp_path, annuals=annuals)) == ["eps_growth_5y", "sales_growth_5y"]
    g = QualityGrowthScreen().growth(Context(world(tmp_path, annuals=annuals, quarters=quarters), AS_OF),
                                     pd.Index(["A"])).loc["A"]
    assert g["eps_growth_5y"] == pytest.approx(4 ** (1 / 5) - 1)      # 4 x 0.25 = 1.0, as the annual
    assert g["sales_growth_5y"] == pytest.approx(2 ** (1 / 5) - 1)    # 4 x 125 = 500


def test_the_annual_report_beats_a_quarter_sum(tmp_path):
    quarters = [(pe, 0.5, 125.0) for pe in ("2018-03-31", "2018-06-30", "2018-09-30", "2018-12-31")]
    g = QualityGrowthScreen().growth(Context(world(tmp_path, quarters=quarters), AS_OF), pd.Index(["A"])).loc["A"]
    assert g["eps_growth_5y"] == pytest.approx(4 ** (1 / 5) - 1)      # the annual's 1.0, not the sum's 2.0


def test_three_quarters_are_not_a_year(tmp_path):
    annuals = {k: v for k, v in ANNUALS.items() if k != "2018-12-31"}
    quarters = [(pe, 0.25, 125.0) for pe in ("2018-06-30", "2018-09-30", "2018-12-31")]
    assert "eps_growth_5y" in failed(world(tmp_path, annuals=annuals, quarters=quarters))


def test_four_quarters_with_a_gap_are_not_a_year(tmp_path):
    annuals = {k: v for k, v in ANNUALS.items() if k != "2018-12-31"}
    quarters = [(pe, 0.25, 125.0) for pe in ("2017-12-31", "2018-06-30", "2018-09-30", "2018-12-31")]  # no Q1
    assert "eps_growth_5y" in failed(world(tmp_path, annuals=annuals, quarters=quarters))


@pytest.mark.parametrize("days_off, ok", [(45, True), (46, False)])
def test_the_earlier_year_may_end_up_to_45_days_off(tmp_path, days_off, ok):
    pe = (pd.Timestamp("2020-12-31") + pd.Timedelta(days=days_off)).strftime("%Y-%m-%d")
    annuals = {**{k: v for k, v in ANNUALS.items() if k != "2020-12-31"}, pe: ANNUALS["2020-12-31"]}
    assert bool(passed(world(tmp_path, annuals=annuals))["eps_growth_3y"]) is ok


def test_growth_uses_the_newest_year_known_not_one_still_unfiled(tmp_path):
    # FY2024 (ended 2024-12-31) is filed 45 days later: at AS_OF the newest known year is FY2023.
    data = world(tmp_path, annuals={**ANNUALS, "2024-12-31": (100.0, 9000.0)})
    g = QualityGrowthScreen().growth(Context(data, AS_OF), pd.Index(["A"])).loc["A"]
    assert g["eps_growth_3y"] == pytest.approx(2 ** (1 / 3) - 1)


@pytest.mark.parametrize("age, ok", [(456, True), (457, False)])
def test_a_stale_newest_year_is_no_data(tmp_path, age, ok):
    # The same three years, all moved back so the newest ended `age` days before AS_OF.
    newest = AS_OF - pd.Timedelta(days=age)
    annuals = {(newest - pd.DateOffset(years=n)).strftime("%Y-%m-%d"): v
               for n, v in zip((0, 3, 5), ANNUALS.values())}
    assert bool(passed(world(tmp_path, annuals=annuals))["eps_growth_3y"]) is ok


# -- price conditions -----------------------------------------------------------
def test_a_flat_year_is_not_up(tmp_path):
    flat = np.full(len(DAYS), 100.0)
    assert failed(world(tmp_path, prices=flat)) == ["return_1y", "above_sma"]   # equal to its average too


def test_the_year_is_252_sessions(tmp_path):
    # Up overall, but the close 252 sessions ago was a spike above today's.
    close = np.linspace(100, 150, len(DAYS))
    close[-253] = 151.0
    row = passed(world(tmp_path, prices=close))
    assert not row["return_1y"]
    close[-253], close[-254] = 149.0, 151.0                             # one session earlier: outside the year
    assert passed(world(tmp_path, prices=close))["return_1y"]


def test_below_the_200_day_average_fails(tmp_path):
    close = np.linspace(100, 150, len(DAYS))
    close[-1] = close[-200:-1].mean() - 1                               # up on the year, under its average
    assert failed(world(tmp_path, prices=close)) == ["above_sma"]


def test_less_than_a_year_of_prices_fails(tmp_path):
    close = np.linspace(100, 150, len(DAYS))
    close[: len(DAYS) - 252] = np.nan                                   # listed 251 sessions ago
    assert "return_1y" in failed(world(tmp_path, prices=close))


# -- the real store ---------------------------------------------------------------
def test_the_screen_on_2026_09_30(data):
    sec = data.table("securities").set_index("ticker")["sid"]
    s = QualityGrowthScreen()
    ctx = Context(data, "2026-09-30")
    held = set(sec[sec.isin(s.decide(ctx).index)].index)
    # The explainer's list (its own date): 8 of its 10 pass here; META and VEEV fail only the one-year return.
    assert {"NVDA", "MSFT", "GOOG", "ANET", "FTNT", "V", "DXCM", "ROST"} <= held
    row = s.conditions(ctx, pd.Index([sec["META"], sec["VEEV"]]))
    assert [c for c in CONDITIONS if not row[c].all()] == ["return_1y"]
    assert not row["return_1y"].any()
