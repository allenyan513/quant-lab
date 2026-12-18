"""US Treasury yields (treasury_daily table), by maturity from 1 month to 30 years, as fractions a year (2026-12-18).

The engine's interest on cash follows the 1-month yield (month1), close to the Fed funds rate brokers use as their benchmark.
Known date = that day (the Treasury publishes the day's curve after the close). Like prices, the daily update refetches
the last few trading days, and a store with no rows yet fetches everything from its first trading day. Days the bond
market is closed but the NYSE is open (Columbus Day, Veterans Day) have no row: readers carry the last value forward.
"""
from datetime import date

import pandas as pd

from quantlab.data.schemas import TABLES

COLUMNS = list(TABLES["treasury_daily"].columns)


def start(calendar: pd.DataFrame, fallback: date) -> date:
    """Where a full fetch starts: the store's first trading day (calendar table), or fallback when it has none."""
    days = calendar["date"] if "date" in calendar else pd.Series(dtype="datetime64[ns]")
    return days.min().date() if len(days) else fallback
