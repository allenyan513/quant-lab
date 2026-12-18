"""Portfolio analysis: equity curve and statistics of a backtest (paper trading later too) (2026-11-26).

Input is the total assets after each trading day's close (brokerage.DayRecord) and the benchmark's total-return price (adjusted for splits and dividends). Output:

    statistics (run.json "statistics", all strings)
        total return, annual return, annual volatility, Sharpe (risk-free rate 0), max drawdown,
        benchmark return, benchmark annual return, excess annual return (annual return - benchmark annual),
        turnover (annualized: traded value / average total assets / years), number of fills, fees, dividend income, end equity,
        and when each day's cash is given (2026-12-08, #401): max and average exposure (holdings / equity after the close; holdings
        are net, shorts count negative) and the number of days that ended with negative cash (borrowed money); for a run that held a
        short (2026-12-18), also gross exposure ((long + |short|) / equity: how much was at work on both sides), max and average,
        and the average long and short exposure (long / equity, |short| / equity);
        beta and alpha against the benchmark (2026-12-18), over daily returns less the risk-free rate: beta = cov(r - rf, b - rf) /
        var(b - rf), how closely the strategy moved with the benchmark; alpha = 252 x mean((r - rf) - beta x (b - rf)), the yearly
        return left after what the benchmark explains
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
              cash: pd.Series | None = None, sides: pd.DataFrame | None = None,
              risk_free: pd.Series | None = None) -> tuple[dict[str, str], dict[str, dict]]:
    """equity: row index is the date, value is the total assets after the close. bench: the benchmark's total-return price, indexed by date,
    the first value is the close of the trading day before the start (if missing, count from the first day). cash: the cash after each
    close, on the same dates as equity (optional: without it there are no exposure statistics). sides: columns long and short (negative)
    after each close, given only for a run that held a short: the gross, long and short exposure statistics. risk_free: the risk-free rate
    a year for each day's return, on the same dates (optional: 0). Returns (statistics, charts)."""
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
    if sides is not None:
        stats.update(_sides(equity, sides.astype(float).reindex(equity.index)))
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
        stats.update(_beta_alpha(rets, b, risk_free))
        charts["Equity"]["Benchmark"] = _points(b)
    return stats, charts


def _beta_alpha(rets: pd.Series, b: pd.Series, risk_free: pd.Series | None) -> dict[str, str]:
    """Beta and alpha (module docstring) from the strategy's daily returns and the benchmark rebased to 1 the day before the start."""
    bench = b.pct_change()
    bench.iloc[0] = b.iloc[0] - 1
    rf = (risk_free.reindex(rets.index).fillna(0.0) if risk_free is not None else pd.Series(0.0, index=rets.index)) / YEAR
    x, y = (bench - rf), (rets - rf)
    ok = x.notna() & y.notna()
    x, y = x[ok], y[ok]
    if len(x) < 2 or x.var(ddof=1) <= 0:
        return {}
    beta = x.cov(y) / x.var(ddof=1)
    return {"Beta": _num(beta), "Alpha (Annual)": _pct((y - beta * x).mean() * YEAR)}


def _exposure(equity: pd.Series, cash: pd.Series) -> dict[str, str]:
    """How much of the equity was in holdings after each close (above 100%: on borrowed cash), and how many days cash was below zero."""
    ok = equity > 0
    exposure = ((equity - cash) / equity)[ok & cash.notna()]
    return {"Max Exposure": _pct(exposure.max() if len(exposure) else float("nan")),
            "Average Exposure": _pct(exposure.mean() if len(exposure) else float("nan")),
            "Days With Negative Cash": str(int((cash < 0).sum()))}


def _sides(equity: pd.Series, sides: pd.DataFrame) -> dict[str, str]:
    """Gross exposure ((long + |short|) / equity) and each side's share of equity, over the closes with positive equity."""
    ok = (equity > 0) & sides["long"].notna() & sides["short"].notna()
    long, short = (sides["long"] / equity)[ok], (-sides["short"] / equity)[ok]
    gross = long + short
    nan = float("nan")
    return {"Max Gross Exposure": _pct(gross.max() if len(gross) else nan),
            "Average Gross Exposure": _pct(gross.mean() if len(gross) else nan),
            "Average Long Exposure": _pct(long.mean() if len(long) else nan),
            "Average Short Exposure": _pct(short.mean() if len(short) else nan)}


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
