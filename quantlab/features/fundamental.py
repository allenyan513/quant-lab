"""Fundamental features. The formulas were moved from the old legends/qc-lab/quantconnect/datasets/features.py and
04_stock_grades/model_v1.py, model_v2.py, only the data source changed (Morningstar -> FMP).

Quarterly flow items (profit) are single-quarter numbers, so "the last twelve months" is the sum of the last four
quarters (Inputs.ttm).
Amounts have all been converted to USD at the D-1 exchange rate (api._to_usd), so currency is not a concern here.
Balance sheet items take the latest period (q=0). If the period end of the latest period is over 200 days old it always
counts as unknown (registry.fresh).
"""
from .registry import feature, fresh


@feature("roic", quarters=4, source="qc-lab #7; model_v1",
        note="Invested capital = total_debt + total_equity (missing debt counts as 0). Morningstar's invested_capital differs slightly (includes finance leases)")
def roic(x):
    """Operating income over the latest four quarters ÷ invested capital. Invested capital ≤ 0 or missing = not computable."""
    invested = x.item("total_debt").fillna(0) + x.item("total_equity")
    return fresh(x, x.ttm("operating_income") / invested.where(invested > 0))


@feature("earnings_yield", quarters=4, source="qc-lab #9; model_v2",
        note="Net income from non-USD statements is converted to USD at the D−1 exchange rate")
def earnings_yield(x):
    """Net income over the latest four quarters ÷ market cap (D−1 close). Net income is already in USD (api._to_usd)."""
    cap = x.base["market_cap"]
    return fresh(x, x.ttm("net_income") / cap.where(cap > 0))


@feature("profit_stability", quarters=8, source="qc-lab #41; model_v3")
def profit_stability(x):
    """Net income over the latest 8 quarters: "std ÷ mean of absolute values", negated (steadier is larger). Needs at least 6 quarters."""
    ni = x.quarters("net_income", 8)
    enough = ni.notna().sum(axis=1) >= 6
    return fresh(x, -(ni.std(axis=1, ddof=1) / ni.abs().mean(axis=1)).where(enough))


@feature("gross_profitability", quarters=4, source="Novy-Marx 2013")
def gross_profitability(x):
    """Gross profit over the latest four quarters ÷ total assets (latest quarter). Total assets ≤ 0 or missing = not computable."""
    assets = x.item("total_assets")
    return fresh(x, x.ttm("gross_profit") / assets.where(assets > 0))


@feature("sue", quarters=12, source="Foster, Olsen & Shevlin 1984; qc-lab 03_sue_research",
        note="Uses the year-over-year change in net income, not EPS or analyst estimates")
def sue(x):
    """Standardized unexpected earnings: latest net income minus the same quarter a year ago, divided by the std
    of that year-over-year change over the latest 8 quarters. Needs at least 4 year-over-year changes."""
    ni = x.quarters("net_income", 12)
    change = ni - ni.shift(-4, axis=1)                    # each period minus the same period a year ago: columns 0..7 are valid
    change = change[list(range(8))]
    enough = change.notna().sum(axis=1) >= 4
    return fresh(x, (change[0] / change.std(axis=1, ddof=1)).where(enough))
