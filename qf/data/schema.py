"""Every dataset qf stores: its key, when each row becomes KNOWN, and whether
a strategy may see it at all.

The one rule (docs/framework-design.md section 2): at a decision made at the
close of session `as_of`, a strategy sees a row only if

    row[known] <= as_of

`known` is always a SESSION date (the close at which the row can be used),
never a raw timestamp - each importer turns its source's timestamp into one.

`visible=False` datasets are for the simulator and the analysis only (future
returns, delisting outcomes, P6's legacy flags): Data refuses to hand them to
a strategy's Context.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Dataset:
    name: str
    key: tuple[str, ...]
    known: str | None          # session column; None = static (known from the start)
    visible: bool
    doc: str


DATASETS: dict[str, Dataset] = {d.name: d for d in [
    Dataset("calendar", ("date",), "date", True,
            "Trading sessions: the days enough stocks traded."),
    Dataset("securities", ("sid",), None, True,
            "One row per company (sid = CIK, or SYM-<ticker> without one): name, sector, "
            "industry, exchange - TODAY's values (FMP has no history; P6 note)."),
    Dataset("listings", ("sid", "month"), "month_end", True,
            "Which ticker carries the company in each month (P6: the listing whose prices run "
            "latest, then the most traded). Daily prices follow it."),
    Dataset("prices_daily", ("sid", "date"), "date", True,
            "Dividend-adjusted open/high/low/close and volume of the month's listing; `ret` is "
            "the day's return inside that listing's own series (P7 limits: outside -90%..+300% "
            "= data error, NaN)."),
    Dataset("monthly", ("sid", "month"), "month_end", True,
            "The month-end panel: real price, market cap, size group and returns from P6 (nothing "
            "from the future); TTM fundamentals as known at the month end and P8's 18 factors, "
            "computed by qf/data/fundamentals.py; qf's own point-in-time `eligible`."),
    Dataset("statements", ("sid", "kind", "period_end"), "known", True,
            "Quarterly and annual statements (P6), known from the session whose close follows "
            "the SEC acceptance time (placeholder dates: SEC deadline, P6 6.2)."),
    Dataset("earnings", ("sid", "announced"), "known", True,
            "Earnings announcements (P10): EPS / revenue actual and estimate, SUE, revenue "
            "surprise, EAR. day0 = first session on/after the date; known at the close of "
            "day0 + 2 sessions, which with `known <= as_of` is exactly P10's rule."),
    Dataset("delistings", ("sid",), "last_trade", False,
            "How a company's trading ended (P6): kind (acquisition / forced) and the extra "
            "return applied (-30% forced, 0 acquisition). For the simulator only."),
    Dataset("p6_legacy", ("sid", "month"), "month_end", False,
            "P6's eligible flag, glitch flag and next-month return (eligible and glitch look one "
            "month ahead, design doc 10b), P6's own fundamentals and 16 factors, and the market cap and "
            "price P5-P12 ran on (before the 10/26 fix, design doc 10e). Kept only to reproduce "
            "P5-P12: Data(universe='p6') swaps them into `monthly`."),
    Dataset("french", ("month",), None, False,
            "Fama-French 5 factors + momentum + risk-free, monthly (P7). For analysis only."),
    Dataset("etf_daily", ("symbol", "date"), "date", False,
            "Dividend-adjusted daily closes of reference ETFs (SPY), the market line a backtest is "
            "drawn against - not a stock, never in a universe. For analysis only."),
]}


def get(name: str) -> Dataset:
    try:
        return DATASETS[name]
    except KeyError:
        raise KeyError(f"unknown dataset {name!r}; known: {', '.join(DATASETS)}") from None
