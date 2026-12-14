"""quantlab/research/allocation.py: the numbers of a portfolio, against answers worked out by hand."""
import json
import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantlab.data import calendar as cal
from quantlab.engine.statistics import summarize
from quantlab.research import allocation as A


def rates(first="2007-01", last="2030-12", monthly=0.0) -> pd.Series:
    return pd.Series(monthly, index=pd.period_range(first, last, freq="M").to_timestamp("M"))


def from_returns(first: date, returns) -> pd.Series:
    """A portfolio that starts at 100 at the close before `first` and then earns `returns`, one per trading day."""
    days = [cal.prev_session(first)]
    for _ in returns:
        days.append(cal.next_session(days[-1]))
    return pd.Series(100 * np.cumprod([1.0, *(1 + np.asarray(returns, float))]), index=pd.DatetimeIndex(days))


def year_of(year: int, total: float) -> list[float]:
    """Equal daily returns that make `total` over a calendar year."""
    n = len(cal.sessions_between(date(year, 1, 1), date(year, 12, 31)))
    return [(1 + total) ** (1 / n) - 1] * n


def test_sharpe_and_sortino_are_net_of_the_risk_free_rate():
    v = from_returns(date(2024, 1, 2), [0.02, -0.01] * 10)               # 20 of January 2024's 21 trading days
    free = A.measure(v, rates())
    assert free["sharpe"] == pytest.approx(0.005 / np.std([0.02, -0.01] * 10, ddof=1) * math.sqrt(252))
    assert free["sortino"] == pytest.approx(0.005 / math.sqrt(0.01 ** 2 / 2) * math.sqrt(252))
    per_day = 1.021 ** (1 / 21) - 1                                       # 2.1% for the month, spread over its 21 days
    net = A.measure(v, rates(monthly=0.021))
    assert net["sharpe"] == pytest.approx((0.005 - per_day) / np.std([0.02, -0.01] * 10, ddof=1) * math.sqrt(252))
    assert net["sortino"] == pytest.approx(
        (0.005 - per_day) / math.sqrt((0.01 + per_day) ** 2 / 2) * math.sqrt(252))
    assert net["annual"] == free["annual"] and net["volatility"] == free["volatility"]


def test_holding_cash_has_no_sharpe_to_show():
    """Earning exactly the risk-free rate is not skill. With the rate taken as 0 it would look like a great investment."""
    rf = rates(monthly=0.003)
    days = pd.DatetimeIndex(cal.sessions_between(date(2024, 1, 2), date(2024, 12, 31)))
    noise = np.where(np.arange(len(days)) % 2, 1e-5, -1e-5)
    v = from_returns(days[0].date(), A.daily_risk_free(rf, days).to_numpy() + noise)
    assert abs(A.measure(v, rf)["sharpe"]) < 0.5
    assert A.measure(v, rates())["sharpe"] > 100


def test_risk_free_rate_is_spread_over_the_month_and_carried_past_its_end():
    rf = rates("2024-01", "2024-02", monthly=0.01)
    days = pd.DatetimeIndex(cal.sessions_between(date(2024, 1, 2), date(2024, 3, 28)))
    d = A.daily_risk_free(rf, days)
    assert (1 + d["2024-01"]).prod() - 1 == pytest.approx(0.01) and (1 + d["2024-02"]).prod() - 1 == pytest.approx(0.01)
    assert d["2024-03"].to_numpy() == pytest.approx(d["2024-02"].iloc[0])
    v = from_returns(days[0].date(), [0.001] * len(days))
    assert A.measure(v, rf)["rf_carried_days"] == len(days[days >= "2024-03-01"]) == 20
    assert A.measure(v, rates())["rf_carried_days"] == 0
    with pytest.raises(ValueError, match="starts in 2024-01"):
        A.daily_risk_free(rf, pd.DatetimeIndex(["2023-12-29"]))


def test_a_drawdown_that_recovered():
    v = from_returns(date(2024, 1, 2), [0.10, -0.50, 0.20, 1.0, 0.01])    # 110, 55, 66, 132, 133.32
    m = A.measure(v, rates())
    assert m["max_drawdown"] == pytest.approx(-0.5) and m["calmar"] == pytest.approx(m["annual"] / 0.5)
    assert (m["underwater_from"], m["underwater_to"], m["underwater_days"]) == (date(2024, 1, 2), date(2024, 1, 5), 3)
    assert A.drawdown(v).to_numpy() == pytest.approx([0, -0.5, -0.4, 0, 0])


def test_a_drawdown_that_has_not_recovered():
    """The longest one counts even when it is not the deepest: -50% for three days, then -10% to the end."""
    v = from_returns(date(2024, 1, 2), [-0.5, 1.0, *[0.0] * 3, -0.1, *[0.0] * 10])
    m = A.measure(v, rates())
    assert m["max_drawdown"] == pytest.approx(-0.5) and m["underwater_to"] is None
    assert m["underwater_from"] == date(2024, 1, 8) and m["last"] == date(2024, 1, 24) and m["underwater_days"] == 16


def test_a_first_day_loss_is_a_drawdown_and_no_loss_is_none():
    assert A.measure(from_returns(date(2024, 1, 2), [-0.2, 0.1]), rates())["max_drawdown"] == pytest.approx(-0.2)
    up = A.measure(from_returns(date(2024, 1, 2), [0.01, 0.02]), rates())
    assert up["max_drawdown"] == 0 and up["underwater_days"] == 0 and up["underwater_from"] is None
    assert math.isnan(up["calmar"]) and math.isnan(up["sortino"])


def test_worst_year_counts_only_complete_years():
    v = from_returns(date(2021, 1, 4), [*year_of(2021, 0.10), *year_of(2022, -0.18), *year_of(2023, 0.05), *[-0.05] * 20])
    m = A.measure(v, rates())                                            # January 2024 is far worse, but not a year
    assert m["worst_year"] == 2022 and m["worst_year_return"] == pytest.approx(-0.18)
    short = A.measure(v, rates(), start="2022-01-04")                    # 2022 without its first day
    assert short["worst_year"] == 2023
    none = A.measure(v, rates(), start="2024")
    assert none["worst_year"] is None and math.isnan(none["worst_year_return"])


def test_rolling_returns():
    up, down = [1.10 ** (1 / 252) - 1] * 756, [0.90 ** (1 / 252) - 1] * 252
    v = from_returns(date(2015, 1, 2), up + down)
    m = A.measure(v, rates())
    assert m["worst_3y"] == pytest.approx((1.1 ** 2 * 0.9) ** (1 / 3) - 1)   # the last three years: two up, one down
    assert A.rolling(v, 3).iloc[0] == pytest.approx(0.10) and len(A.rolling(v, 3)) == 253
    assert m["worst_3y"] <= m["median_3y"] <= 0.10 + 1e-9
    assert math.isnan(m["worst_5y"]) and A.rolling(v, 5).empty


def test_a_part_of_the_history():
    v = from_returns(date(2021, 1, 4), [*year_of(2021, 0.10), *year_of(2022, -0.18), *year_of(2023, 0.05)])
    m = A.measure(v, rates(), start="2023")
    assert m["first"] == date(2023, 1, 3) and m["last"] == date(2023, 12, 29)
    assert (1 + m["annual"]) ** (m["days"] / 252) == pytest.approx(1.05)
    assert m["max_drawdown"] == pytest.approx(0, abs=1e-12)               # the fall of 2022 is not part of it
    for end in ("2022", "2022-12-31", date(2022, 12, 31)):                # a bare year means all of it
        assert A.measure(v, rates(), end=end)["last"] == date(2022, 12, 30)
    with pytest.raises(ValueError, match="nothing to measure"):
        A.measure(v, rates(), start="2024")


def test_compare_is_one_row_each_and_refuses_different_days():
    a, b = from_returns(date(2024, 1, 2), [0.01, -0.02, 0.03]), from_returns(date(2024, 1, 2), [0.0, 0.01, 0.0])
    t = A.compare({"a": a, "b": b}, rates())
    assert list(t.index) == ["a", "b"] and t.loc["a", "max_drawdown"] == pytest.approx(-0.02)
    late = b.iloc[1:]
    with pytest.raises(ValueError, match="late and a do not cover the same days"):
        A.compare({"a": a, "late": late}, rates())
    assert len(A.compare({"a": a, "late": late}, rates(), start="2024-01-03")) == 2


def test_values_with_holes_are_refused():
    v = from_returns(date(2024, 1, 2), [0.01, 0.01, 0.01])
    with pytest.raises(ValueError, match="missing on 1 days"):
        A.measure(v.where(v.index != v.index[2]), rates())
    with pytest.raises(ValueError, match="ascending"):
        A.measure(v.iloc[::-1], rates())


def test_growth_agrees_with_the_engines_statistics(tmp_path):
    """Read back from what a run saves, the numbers both have are the engine's, first day included."""
    rng = np.random.default_rng(0)
    v = from_returns(date(2022, 1, 3), [-0.03, *rng.normal(0.0004, 0.01, 600)]) * 1000
    bench = from_returns(date(2022, 1, 3), rng.normal(0.0003, 0.01, 601))
    by_day = lambda s: s.set_axis([t.date() for t in s.index])           # noqa: E731
    stats, charts = summarize(by_day(v.iloc[1:]), 100_000, by_day(bench))
    (tmp_path / "charts").mkdir()
    (tmp_path / "charts" / "Equity.json").write_text(json.dumps({"series": charts["Equity"]}))
    g = A.growth(tmp_path)
    assert list(g.columns) == ["Strategy", "Benchmark"] and (g.iloc[0] == 1).all() and len(g) == 602
    m, b = A.measure(g["Strategy"], rates()), A.measure(g["Benchmark"], rates())
    assert f"{m['annual']:.2%}" == stats["Annual Return"] and f"{m['volatility']:.2%}" == stats["Annual Volatility"]
    assert f"{m['sharpe']:.2f}" == stats["Sharpe Ratio"] and f"{m['max_drawdown']:.2%}" == stats["Max Drawdown"]
    assert f"{b['annual']:.2%}" == stats["Benchmark Annual Return"]
    with pytest.raises(FileNotFoundError, match="placed no orders"):
        A.growth(tmp_path / "other")


def test_risk_free_reads_the_monthly_rate(store):
    rf = A.risk_free(store)
    assert rf.to_numpy() == pytest.approx(0.03 / 12) and (rf.index == rf.index.to_period("M").to_timestamp("M")).all()
