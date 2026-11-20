"""基本面因子（M2 文档 4.2 节；PRD 4.1 节）。公式从旧 legends/qc-lab/quantconnect/datasets/features.py 和
04_stock_grades/model_v1.py、model_v2.py 搬，只换数据来源（Morningstar → FMP）。

季度的流量项（利润）是单季度的数（契约 K2），所以"最近十二个月"是最近四个季度之和（Inputs.ttm）。
金额都已经按 D−1 的汇率换成美元（api._to_usd），这里不用管币种。
资产负债表的科目取最近一期（q=0）。最近一期的期末超过 200 天的一律算作未知（registry.fresh）。
"""
from .registry import factor, fresh


@factor("roic", quarters=4, source="qc-lab #7；model_v1",
        note="投入资本 = total_debt + total_equity（债务缺失按 0）。Morningstar 的 invested_capital 口径略有不同（含融资租赁）")
def roic(x):
    """最近四个季度营业利润之和 ÷ 投入资本。投入资本 ≤ 0 或缺失 = 无法计算。"""
    invested = x.item("total_debt").fillna(0) + x.item("total_equity")
    return fresh(x, x.ttm("operating_income") / invested.where(invested > 0))


@factor("earnings_yield", quarters=4, source="qc-lab #9；model_v2",
        note="非美元报表的净利润按 D−1 的汇率换成美元（M2 文档 11.1 节）")
def earnings_yield(x):
    """最近四个季度净利润之和 ÷ 市值（D−1 收盘）。净利润已经换成美元（api._to_usd）。"""
    cap = x.base["market_cap"]
    return fresh(x, x.ttm("net_income") / cap.where(cap > 0))


@factor("profit_stability", quarters=8, source="qc-lab #41；model_v3")
def profit_stability(x):
    """最近 8 个季度净利润的"标准差 ÷ 绝对值的均值"，取负号（越稳越大）。至少要 6 个季度。"""
    ni = x.quarters("net_income", 8)
    enough = ni.notna().sum(axis=1) >= 6
    return fresh(x, -(ni.std(axis=1, ddof=1) / ni.abs().mean(axis=1)).where(enough))


@factor("gross_profitability", quarters=4, source="Novy-Marx 2013")
def gross_profitability(x):
    """最近四个季度毛利之和 ÷ 总资产（最近一期）。总资产 ≤ 0 或缺失 = 无法计算。"""
    assets = x.item("total_assets")
    return fresh(x, x.ttm("gross_profit") / assets.where(assets > 0))


@factor("sue", quarters=12, source="Foster, Olsen & Shevlin 1984；qc-lab 03_sue_research",
        note="用净利润的同比变化，不用每股收益和分析师预期")
def sue(x):
    """标准化的意外盈利：最近一期净利润减去上年同期，除以"同比变化"在最近 8 期里的标准差。
    同比变化至少要有 4 期。"""
    ni = x.quarters("net_income", 12)
    change = ni - ni.shift(-4, axis=1)                    # 每一期减去上年同期：列 0..7 有效
    change = change[list(range(8))]
    enough = change.notna().sum(axis=1) >= 4
    return fresh(x, (change[0] / change.std(axis=1, ddof=1)).where(enough))
