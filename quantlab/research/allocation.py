"""How to measure an asset allocation (a few ETFs at fixed weights): risk and return of a whole portfolio (issue #411).

The ruler (grading.py) scores a ranking of stocks; this scores the equity curve of a backtest.

    rf = risk_free(open_store())                           # the monthly risk-free rate
    g = growth("data/runs/<run_id>")                       # daily value of the strategy and its benchmark, 1 at the start
    measure(g["Strategy"], rf)                             # one portfolio -> a dict of numbers
    measure(g["Strategy"], rf, end="2017")                 # one part of the history, up to the end of 2017
    compare({"base": a, "annual": b}, rf)                  # several portfolios over the same days -> a table, one row each
    drawdown(a), rolling(a, 3)                             # series, for charts

What measure returns (returns and shares are decimals: 0.05 = 5%):

    annual, volatility         per year, as in the engine's statistics (252 trading days a year)
    sharpe                     mean daily return above the risk-free rate / its standard deviation, per year. The engine's Sharpe takes
                               the rate as 0, which flatters whatever holds short bonds: SHY 2008-2026 is 1.05 there and 0.14 here
    sortino                    the same over the downside deviation: only days below the risk-free rate count as risk
    max_drawdown               the worst fall from a previous high (negative)
    calmar                     annual / the size of max_drawdown
    underwater_days            the longest time below a previous high, in calendar days, from that high to the day it was reached again
    underwater_from, _to       when that was. _to is None: not recovered by the end (the days are then counted to the last day)
    worst_year, worst_year_return    the worst calendar year, out of the years that are complete
    worst_3y, median_3y, worst_5y, median_5y    annual return over every 3 (5) year stretch: the worst and the middle one
    first, last, days          the days measured
    rf_carried_days            on how many of them the rate was not published yet, so the last known month's was used

A number that cannot be computed (a window too short, no complete year) is NaN, or None for a date or a year.
Highs start at the first day of the part measured: a sub-period does not know the highs before it.
"""
import json
import math
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data.store import Store

from .ff import ff_factors

YEAR = 252                      # trading days in a year, as in quantlab/engine/statistics.py
ROLLING_YEARS = (3, 5)


# -- Read --

def growth(run_dir: str | Path) -> pd.DataFrame:
    """A backtest's daily value, 1 at the start: columns Strategy and (if it had one) Benchmark, dividends included.
    The first row is the trading day before the backtest, so the first day's return counts, as in the engine's statistics."""
    path = Path(run_dir) / "charts" / "Equity.json"
    if not path.is_file():
        raise FileNotFoundError(f"{run_dir} has no charts/Equity.json: the run placed no orders, or it did not finish")
    series = json.loads(path.read_text(encoding="utf-8"))["series"]
    out = pd.DataFrame({k: pd.Series({pd.Timestamp(d): v for d, v in series[k]}, dtype=float)
                        for k in ("Strategy", "Benchmark") if k in series})
    out.loc[pd.Timestamp(cal.prev_session(out.index[0].date()))] = 1.0
    return out.sort_index()


def risk_free(store: Store) -> pd.Series:
    """The risk-free rate of each month (decimals, indexed by month end), from the Fama-French data.
    Not the daily one: it is rounded to 0.01% a day, so all of 2017 adds up to 0 instead of 0.8%."""
    return ff_factors(store)["rf"]


def daily_risk_free(rf: pd.Series, days: pd.DatetimeIndex) -> pd.Series:
    """The monthly rate spread evenly over the trading days of its month. After the last month published: that month's daily rate."""
    monthly = pd.Series(rf.to_numpy(float), index=pd.PeriodIndex(pd.DatetimeIndex(rf.index), freq="M")).sort_index()
    per_day = pd.Series({m: (1 + v) ** (1 / len(cal.sessions_between(m.start_time.date(), m.end_time.date()))) - 1
                         for m, v in monthly.items()})
    months = pd.PeriodIndex(days, freq="M")
    if len(months) and months[0] < per_day.index[0]:
        raise ValueError(f"The risk-free rate starts in {per_day.index[0]}, the returns in {months[0]}")
    every = pd.period_range(per_day.index[0], max(per_day.index[-1], months.max()), freq="M") if len(months) else per_day.index
    return pd.Series(per_day.reindex(every).ffill().reindex(months).to_numpy(float), index=days)


# -- Measure --

def measure(value: pd.Series, rf: pd.Series, start: str | date | None = None, end: str | date | None = None) -> dict:
    """One portfolio's numbers (see the module docstring). value: its daily value (any scale; the first one is only where the first return
    starts from), indexed by date. rf: from risk_free. start, end: measure only the returns of these days (both included)."""
    r = _returns(value, start, end)
    if len(r) < 2:
        raise ValueError(f"Only {len(r)} daily returns between {start or 'the start'} and {end or 'the end'}: nothing to measure")
    nav = _nav(r)
    annual = nav.iloc[-1] ** (YEAR / len(r)) - 1 if nav.iloc[-1] > 0 else math.nan
    excess = r - daily_risk_free(rf, r.index)
    downside = math.sqrt((excess.clip(upper=0) ** 2).mean())
    worst = float(_drawdown(nav).min())
    under = _longest_underwater(nav)
    year, year_return = _worst_year(r)
    out = {"annual": annual, "volatility": r.std() * math.sqrt(YEAR),
           "sharpe": _ratio(excess.mean(), excess.std()) * math.sqrt(YEAR),
           "sortino": _ratio(excess.mean(), downside) * math.sqrt(YEAR),
           "max_drawdown": worst, "calmar": _ratio(annual, -worst),
           "underwater_days": under[0], "underwater_from": under[1], "underwater_to": under[2],
           "worst_year": year, "worst_year_return": year_return}
    for n in ROLLING_YEARS:
        roll = _rolling(nav, n)
        out[f"worst_{n}y"], out[f"median_{n}y"] = roll.min(), roll.median()
    last_rate = pd.Period(pd.DatetimeIndex(rf.index).max(), freq="M")
    out |= {"first": r.index[0].date(), "last": r.index[-1].date(), "days": len(r),
            "rf_carried_days": int((pd.PeriodIndex(r.index, freq="M") > last_rate).sum())}
    return {k: float(v) if isinstance(v, np.floating) else v for k, v in out.items()}


def compare(values: dict[str, pd.Series], rf: pd.Series, start: str | date | None = None,
            end: str | date | None = None) -> pd.DataFrame:
    """Several portfolios -> one row each, columns as measure. They must cover the same days: a portfolio that missed 2008 would
    otherwise look safer than one that did not."""
    days = {name: _returns(v, start, end).index for name, v in values.items()}
    names = list(days)
    for name in names[1:]:
        if not days[name].equals(days[names[0]]):
            raise ValueError(f"{name} and {names[0]} do not cover the same days ({_span(days[name])} against {_span(days[names[0]])}): "
                             "pass start and end")
    return pd.DataFrame.from_dict({name: measure(v, rf, start, end) for name, v in values.items()}, orient="index")


def drawdown(value: pd.Series, start: str | date | None = None, end: str | date | None = None) -> pd.Series:
    """How far below its previous high the portfolio was on each day (0 or negative)."""
    return _drawdown(_nav(_returns(value, start, end))).iloc[1:]


def rolling(value: pd.Series, years: int, start: str | date | None = None, end: str | date | None = None) -> pd.Series:
    """Annual return over the `years` years up to each day. Empty if the history is shorter than that."""
    return _rolling(_nav(_returns(value, start, end)), years)


# -- Internal --

def _returns(value: pd.Series, start, end) -> pd.Series:
    """Daily returns. The first value has none: it is where the first return starts from."""
    v = value.astype(float)
    if not isinstance(v.index, pd.DatetimeIndex) or not v.index.is_monotonic_increasing or v.index.has_duplicates:
        raise ValueError("Daily values must be indexed by date, ascending, one per day")
    if v.isna().any():
        raise ValueError(f"The value is missing on {int(v.isna().sum())} days, the first one {v.index[v.isna()][0]:%Y-%m-%d}")
    r = (v / v.shift() - 1).iloc[1:]
    # text goes to pandas as it is, so end="2017" means all of 2017, not its first day
    first, last = (pd.Timestamp(d) if isinstance(d, date) else d for d in (start, end))
    return r.loc[first:last]


def _nav(r: pd.Series) -> pd.Series:
    """Returns -> value, with the 1 it starts from as the first row (the trading day before the first return)."""
    base = pd.Series([1.0], index=[pd.Timestamp(cal.prev_session(r.index[0].date()))]) if len(r) else pd.Series(dtype=float)
    return pd.concat([base, (1 + r).cumprod()])


def _drawdown(nav: pd.Series) -> pd.Series:
    return nav / nav.cummax() - 1


def _longest_underwater(nav: pd.Series) -> tuple[int, date | None, date | None]:
    """(calendar days, the high it fell from, the day that high was reached again or None). (0, None, None) if it never fell."""
    best, high, below = (0, None, None), nav.index[0], False
    at_high = (nav >= nav.cummax()).to_numpy()
    for day, top in zip(nav.index[1:], at_high[1:], strict=True):
        if top:
            if below and (day - high).days > best[0]:
                best = ((day - high).days, high.date(), day.date())
            high, below = day, False
        else:
            below = True
    if below and (nav.index[-1] - high).days > best[0]:
        best = ((nav.index[-1] - high).days, high.date(), None)
    return best


def _worst_year(r: pd.Series) -> tuple[int | None, float]:
    """The worst calendar year and its return, out of the years whose first and last trading day are both there."""
    years = {}
    for y, part in r.groupby(r.index.year):
        sessions = cal.sessions_between(date(y, 1, 1), date(y, 12, 31))
        if part.index[0].date() == sessions[0] and part.index[-1].date() == sessions[-1]:
            years[int(y)] = float((1 + part).prod() - 1)
    if not years:
        return None, math.nan
    worst = min(years, key=years.get)
    return worst, years[worst]


def _rolling(nav: pd.Series, years: int) -> pd.Series:
    return ((nav / nav.shift(years * YEAR)) ** (1 / years) - 1).dropna()


def _ratio(a: float, b: float) -> float:
    return float(a / b) if b > 0 else math.nan


def _span(days: pd.DatetimeIndex) -> str:
    return f"{days[0]:%Y-%m-%d} to {days[-1]:%Y-%m-%d}, {len(days)} days" if len(days) else "no days"
