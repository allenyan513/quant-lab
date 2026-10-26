"""The factors anyone can study by name: SUE and P8's 18 (qf/data/fundamentals.py).

    from qf.research.factors import FACTORS, HORIZONS
    from qf.research.ic import study
    s = study(FACTORS["sue"].score, "2021-01-01", "2026-08-31", horizons=HORIZONS, name="sue")

`python -m qf study NAME` and the factor page (`/factors/NAME`) both study
them this way, so a study from either is the same registry version. The IC
is of the raw value: negative means the lower the better.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from qf.data.context import Context

HORIZONS = (1, 3, 6, 12)


def sue(ctx: Context, sids: pd.Index) -> pd.Series:
    """The latest earnings surprise announced in the last 120 days (P10)."""
    return ctx.latest("earnings", sids, ["sue"], max_age_days=120)["sue"]


class Monthly:
    """One column of the monthly table as known at the month end."""

    def __init__(self, column: str) -> None:
        self.name = column

    def __call__(self, ctx: Context, sids: pd.Index) -> pd.Series:
        return ctx.monthly([self.name], sids)[self.name]


@dataclass(frozen=True)
class Factor:
    name: str
    label: str          # in Chinese, for the pages
    group: str
    what: str           # how it is computed
    score: object       # (ctx, sids) -> Series


_MONTHLY = [
    ("return_on_capital", "投入资本回报率", "盈利和质量", "营业利润 / (总资产 − 流动负债)，TTM"),
    ("roa", "ROA", "盈利和质量", "净利润 / 总资产，TTM"),
    ("gross_profitability", "毛利 / 总资产", "盈利和质量", "毛利 / 总资产（Novy-Marx），TTM"),
    ("fcf_margin", "自由现金流率", "盈利和质量", "自由现金流 / 营收，TTM"),
    ("profitable", "是否盈利", "盈利和质量", "TTM 净利润 > 0 为 1，否则 0"),
    ("altman_z", "Altman Z", "盈利和质量", "破产风险分数：营运资本、留存收益、EBIT、市值 / 负债、营收，各除以总资产加权"),
    ("earnings_yield", "盈利收益率", "估值", "TTM 净利润 / 市值"),
    ("book_to_market", "账面市值比", "估值", "股东权益 / 市值（权益为负时没有值）"),
    ("sales_to_price", "营收市值比", "估值", "TTM 营收 / 市值"),
    ("dividend_yield", "股息率", "估值", "TTM 普通股分红 / 市值"),
    ("asset_growth", "资产增长", "投资和融资", "总资产 / 12 个月前 − 1"),
    ("share_issuance", "股本增长", "投资和融资", "加权股数 / 12 个月前 − 1：增发为正，回购为负"),
    ("leverage", "杠杆", "投资和融资", "总资产 / 股东权益"),
    ("size", "规模", "价格", "ln(月底市值)"),
    ("momentum_12_1", "动量 12-1", "价格", "过去 12 个月去掉最近 1 个月的复合收益"),
    ("reversal_1m", "1 个月反转", "价格", "当月收益"),
    ("volatility_12m", "波动率", "价格", "过去 252 个交易日（至少 120 天）日收益的年化标准差"),
    ("max_day_1m", "当月最大日涨幅", "价格", "当月日收益的最大值"),
]

FACTORS: dict[str, Factor] = {
    "sue": Factor("sue", "SUE 财报超预期", "财报", "(实际 EPS − 预期 EPS) / 公告前的股价；120 天内最近一次财报（P10）", sue),
    **{n: Factor(n, label, group, what, Monthly(n)) for n, label, group, what in _MONTHLY},
}
