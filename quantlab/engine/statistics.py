"""组合分析：回测（以后还有纸面交易）的净值曲线和统计（2026-11-26）。

输入是每个交易日收盘后的总资产（brokerage.DayRecord）和基准的全收益价格（拆股、分红都调过），输出：

    统计（run.json 的 statistics，都是字符串）
        总收益、年化收益、年化波动、夏普（无风险利率按 0）、最大回撤、
        基准收益、基准年化、超额年化（年化收益 − 基准年化）、
        换手率（年化：成交额 ÷ 平均总资产 ÷ 年数）、成交笔数、手续费、分红收入、期末总资产
    图（charts/）
        净值：策略、基准，都从 1 开始
        回撤：策略

一年按 252 个交易日算。第一天的收益相对于初始资金（第一天开盘前的账户），基准相对于开始前一个交易日的收盘。
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

YEAR = 252


def summarize(equity: pd.Series, start_cash: float, bench: pd.Series | None = None, *, traded: float = 0.0,
              fees: float = 0.0, dividends: float = 0.0, fills: int = 0) -> tuple[dict[str, str], dict[str, dict]]:
    """equity：行索引是日期，值是收盘后的总资产。bench：基准的全收益价格，索引是日期，
    第一个值是开始前一个交易日的收盘（没有就从第一天算）。返回 (统计, 图)。"""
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
    drawdown = nav / nav.cummax().clip(lower=1.0) - 1          # 从 1（初始资金）开始算高点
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
