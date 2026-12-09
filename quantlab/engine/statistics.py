"""Portfolio analysis: equity curve and statistics of a backtest (paper trading later too) (2026-11-26).

Input is the total assets after each trading day's close (brokerage.DayRecord) and the benchmark's total-return price (adjusted for splits and dividends). Output:

    statistics (run.json "statistics", all strings)
        total return, annual return, annual volatility, Sharpe (risk-free rate 0), max drawdown,
        benchmark return, benchmark annual return, excess annual return (annual return - benchmark annual),
        turnover (annualized: traded value / average total assets / years), number of fills, fees, dividend income, end equity,
        and when each day's cash is given (2026-12-08, #401): max and average exposure (holdings / equity after the close; holdings
        are net, shorts count negative) and the number of days that ended with negative cash (borrowed money)
    charts (charts/)
        Equity: strategy and benchmark, both starting from 1
        Drawdown: strategy

A year is 252 trading days. The first day's return is relative to the starting cash (the account before the first day's open); the benchmark is relative to the close of the trading day before the start.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

YEAR = 252


def summarize(equity: pd.Series, start_cash: float, bench: pd.Series | None = None, *, traded: float = 0.0,
              fees: float = 0.0, dividends: float = 0.0, fills: int = 0,
              cash: pd.Series | None = None) -> tuple[dict[str, str], dict[str, dict]]:
    """equity: row index is the date, value is the total assets after the close. bench: the benchmark's total-return price, indexed by date,
    the first value is the close of the trading day before the start (if missing, count from the first day). cash: the cash after each
    close, on the same dates as equity (optional: without it there are no exposure statistics). Returns (statistics, charts)."""
    equity = equity.astype(float)
    n = len(equity)
    if n == 0 or start_cash <= 0:
        return {}, {}
    nav = equity / start_cash
    rets = nav.pct_change()
    rets.iloc[0] = nav.iloc[0] - 1
    years = n / YEAR
    total = nav.iloc[-1] - 1
    annual = _annual(nav.iloc[-1], years)
    vol = rets.std(ddof=1) * math.sqrt(YEAR) if n > 1 else float("nan")
    sharpe = rets.mean() / rets.std(ddof=1) * math.sqrt(YEAR) if n > 1 and rets.std(ddof=1) > 0 else float("nan")
    drawdown = nav / nav.cummax().clip(lower=1.0) - 1          # the high is counted from 1 (the starting cash)
    stats = {
        "Total Return": _pct(total),
        "Annual Return": _pct(annual),
        "Annual Volatility": _pct(vol),
        "Sharpe Ratio": _num(sharpe),
        "Max Drawdown": _pct(drawdown.min()),
        "Turnover (Annual)": _pct(traded / equity.mean() / years if years > 0 and equity.mean() > 0 else float("nan")),
        "Fills": str(int(fills)),
        "Fees": _money(fees),
        "Dividends": _money(dividends),
        "End Equity": _money(equity.iloc[-1]),
    }
    if cash is not None:
        stats.update(_exposure(equity, cash.astype(float).reindex(equity.index)))
    charts = {"Equity": {"Strategy": _points(nav)}, "Drawdown": {"Strategy": _points(drawdown)}}
    if bench is not None and len(bench.dropna()) >= 2:
        b = bench.astype(float).dropna()
        base = b.iloc[0]
        b = (b / base).reindex(nav.index).ffill()
        b_total = b.iloc[-1] - 1
        b_annual = _annual(b.iloc[-1], years)
        stats["Benchmark Return"] = _pct(b_total)
        stats["Benchmark Annual Return"] = _pct(b_annual)
        stats["Excess Annual Return"] = _pct(annual - b_annual)
        charts["Equity"]["Benchmark"] = _points(b)
    return stats, charts


def _exposure(equity: pd.Series, cash: pd.Series) -> dict[str, str]:
    """How much of the equity was in holdings after each close (above 100%: on borrowed cash), and how many days cash was below zero."""
    ok = equity > 0
    exposure = ((equity - cash) / equity)[ok & cash.notna()]
    return {"Max Exposure": _pct(exposure.max() if len(exposure) else float("nan")),
            "Average Exposure": _pct(exposure.mean() if len(exposure) else float("nan")),
            "Days With Negative Cash": str(int((cash < 0).sum()))}


def _annual(growth: float, years: float) -> float:
    if years <= 0 or not math.isfinite(growth) or growth <= 0:
        return float("nan")
    return growth ** (1 / years) - 1


def _points(s: pd.Series) -> list[list]:
    return [[d.isoformat() if hasattr(d, "isoformat") else str(d), None if not np.isfinite(v) else round(float(v), 6)]
            for d, v in s.items()]


def _pct(x: float) -> str:
    return "—" if x is None or not math.isfinite(x) else f"{x * 100:.2f}%"


def _num(x: float) -> str:
    return "—" if x is None or not math.isfinite(x) else f"{x:.2f}"


def _money(x: float) -> str:
    return "—" if x is None or not math.isfinite(x) else f"${x:,.0f}"
