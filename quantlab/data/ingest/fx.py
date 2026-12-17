"""FX rates (fx_daily table): how many dollars 1 unit of this currency is worth.

Amounts in statements are in the statement currency (currency column; about 3% of companies are not in USD), while
prices and market caps are in USD. Features use this table to convert statement amounts to USD.

The source gives each currency's daily rate (FMP: USD*** bars, stored as their reciprocal); only days the NYSE is
open are kept.
Known date = that day (knowable at that day's close). The FX day ends at 17:00 Eastern, and the daily update fetches
after 16:30, so that day's value may still change slightly;
when the last 5 trading days are refetched the next day, the new value wins (same as prices).

Covers all currencies seen in statements (excluding USD). Newly seen currencies fetch the full history from FX_START.
"""
from datetime import date

import pandas as pd

from quantlab.data.schemas import TABLES

COLUMNS = list(TABLES["fx_daily"].columns)
FX_START = date(2006, 1, 1)


def used_currencies(statements: pd.DataFrame) -> list[str]:
    """Currencies seen in statements (excluding USD and nulls), sorted. statements only needs a currency column."""
    c = statements["currency"].dropna().astype(str).str.upper().str.strip()
    return sorted(set(c[(c != "") & (c != "USD")]))
